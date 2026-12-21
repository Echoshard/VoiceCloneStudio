from pathlib import Path
import os
import random
import shutil
import subprocess
import sys
import threading
import traceback
import webbrowser
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

# Import speech synthesis core
import audiobook
import VoiceCore
import PocketVoice

SAMPLE_TEXT = VoiceCore.VOICE_ANCHOR_TEXT
OMNIVOICE = "OmniVoice"
POCKET_TTS = "Pocket TTS"

VOICE_DESIGN_OPTIONS = {
    "Gender": ["", "female", "male"],
    "Age": ["", "child", "teenager", "young adult", "middle-aged", "elderly"],
    "Pitch": ["", "very low pitch", "low pitch", "moderate pitch", "high pitch", "very high pitch"],
    "Accent": [
        "",
        "american accent",
        "british accent",
        "australian accent",
        "canadian accent",
        "indian accent",
        "chinese accent",
        "korean accent",
        "japanese accent",
        "portuguese accent",
        "russian accent",
    ],
}


def needs_download_prompt(engine, cloning):
    from huggingface_hub import constants, get_token

    if constants.HF_HUB_OFFLINE or get_token():
        return False
    cache = Path(constants.HF_HUB_CACHE)
    if engine == OMNIVOICE:
        return not any((cache / "models--k2-fsa--OmniVoice/snapshots").glob("*/model.safetensors"))
    repos = ["kyutai--pocket-tts"]
    if not cloning:
        repos.append("kyutai--pocket-tts-without-voice-cloning")
    pattern = f"*/languages/{PocketVoice.MODEL_NAME}/model.safetensors"
    return not any(
        path.is_file() for repo in repos
        for path in (cache / f"models--{repo}" / "snapshots").glob(pattern)
    )


class HuggingFaceDialog(tk.Toplevel):
    def __init__(self, parent, download=False, cloning=False):
        super().__init__(parent)
        self.accepted = False
        self.busy = False
        self.title("Hugging Face")
        self.transient(parent)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", self.cancel)
        self.bind("<Return>", self.submit)
        body = ttk.Frame(self, style="Card.TFrame", padding=18)
        body.pack(fill="both", expand=True)
        title = "Before downloading the model" if download else "Hugging Face access"
        ttk.Label(body, text=title, style="CardTitle.TLabel").pack(anchor="w")
        message = (
            "For Pocket TTS cloning, accept the model terms and paste a read token from the same account."
            if cloning else
            "Public models work without a token. For Pocket TTS cloning, accept the model terms and use a read token."
        )
        ttk.Label(body, text=message, wraplength=440, style="Body.TLabel").pack(anchor="w", pady=10)
        links = ttk.Frame(body, style="Card.TFrame")
        links.pack(anchor="w")
        for label, url in (
            ("Pocket TTS terms", "https://huggingface.co/kyutai/pocket-tts"),
            ("Create read token", "https://huggingface.co/settings/tokens"),
        ):
            ttk.Button(links, text=label, command=lambda link=url: webbrowser.open(link)).pack(side="left", padx=(0, 6))
        ttk.Label(body, text="Hugging Face access token", style="Body.TLabel").pack(anchor="w", pady=(16, 4))
        self.entry = ttk.Entry(body, show="*", width=52, exportselection=False)
        self.entry.pack(fill="x")
        self.feedback = ttk.Label(body, style="Info.TLabel", wraplength=440,
                                  text="Saving verifies the token and stores it in the local Hugging Face cache.")
        self.feedback.pack(anchor="w", pady=(6, 16))
        actions = ttk.Frame(body, style="Card.TFrame")
        actions.pack(fill="x")
        self.save = ttk.Button(actions, text="Save and continue" if download else "Save token",
                               style="Success.TButton", command=self.submit)
        self.save.pack(side="right")
        ttk.Button(actions, text="Cancel", command=self.cancel).pack(side="left")
        if download:
            ttk.Button(actions, text="Try without token", command=self.skip).pack(side="left", padx=6)
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.grab_set()
        self.entry.focus_set()

    def cancel(self, event=None):
        if not self.busy:
            self.destroy()

    def skip(self):
        if not self.busy:
            self.accepted = True
            self.destroy()

    def submit(self, event=None):
        if self.busy:
            return
        token = self.entry.get().strip()
        if not token.startswith("hf_") or any(char.isspace() for char in token):
            self.feedback.configure(text="Paste a personal access token beginning with hf_.")
            return
        self.busy = True
        self.entry.delete(0, "end")
        self.entry.configure(state="disabled")
        self.save.configure(state="disabled")
        self.feedback.configure(text="Checking token with Hugging Face...")
        threading.Thread(target=self.verify, args=(token,), daemon=True).start()

    def verify(self, token):
        try:
            from huggingface_hub import login
            login(token=token, add_to_git_credential=False, skip_if_logged_in=False)
        except Exception:
            # Authentication errors can contain sensitive request details.
            self.after(0, self.finish, False)
        else:
            self.after(0, self.finish, True)

    def finish(self, success):
        self.busy = False
        if success:
            PocketVoice._load_model.cache_clear()
            self.accepted = True
            self.destroy()
            return
        self.entry.configure(state="normal")
        self.save.configure(state="normal")
        self.feedback.configure(text="Could not save the token. Check your token and connection, then retry.")
        self.entry.focus_set()


class AudiobookTab(ttk.Frame):
    def __init__(self, parent, studio_win):
        super().__init__(parent, style="Root.TFrame", padding=0)
        self.studio_win = studio_win
        self.stop_event = threading.Event()
        self.sample_stop_event = threading.Event()
        self.omnivoice_device = "Detecting..."

        # Variables
        self.ref_audio_var = tk.StringVar()
        self.engine_var = tk.StringVar(value=OMNIVOICE)
        self.pocket_preset_var = tk.StringVar(value=PocketVoice.PRESET_VOICES[0])
        self.output_dir_var = tk.StringVar()
        self.voice_gender_var = tk.StringVar(value="male")
        self.voice_age_var = tk.StringVar(value="middle-aged")
        self.voice_pitch_var = tk.StringVar(value="moderate pitch")
        self.voice_accent_var = tk.StringVar(value="american accent")
        self.voice_var = tk.StringVar()
        self.temp_var = tk.DoubleVar(value=0.7)
        self.speed_var = tk.DoubleVar(value=1.0)
        self.steps_var = tk.IntVar(value=32)
        self.chunk_size_var = tk.IntVar(value=3)
        # Voice auditioning: each Sample is a fresh random voice; "Save Sample"
        # keeps the last one and uses it as the clone reference for the book.
        self.last_sample_path = os.path.abspath("quick_sample.wav")
        self.saved_voice_path = None
        self._sample_proc = None  # non-Windows sample playback process
        self.overwrite_existing_var = tk.BooleanVar(value=False)
        self.combine_mp3_var = tk.BooleanVar(value=True)
        self.mp3_name_var = tk.StringVar(value="final_output")
        self.status_var = tk.StringVar(value="Ready")
        self.sentence_info_var = tk.StringVar(value="")

        self._build_layout()
        self._update_voice_prompt()
        self._update_engine()

        # Traces
        for var in (
            self.voice_gender_var,
            self.voice_age_var,
            self.voice_pitch_var,
            self.voice_accent_var,
        ):
            var.trace_add("write", self._update_voice_prompt)

    def _get_reference_audio(self):
        if self.voice_notebook.select() != str(self.clone_voice_tab):
            return None
        path = self.ref_audio_var.get().strip()
        if not path:
            alternative = "Presets" if self.engine_var.get() == POCKET_TTS else "Generate"
            raise ValueError(f"Select reference audio in Clone, or switch to {alternative}.")
        if not os.path.isfile(path):
            raise ValueError(f"Reference audio file not found: {path}")
        return path

    def set_omnivoice_device(self, device):
        self.omnivoice_device = device
        self._update_device_label()

    def _update_device_label(self):
        engine = self.engine_var.get()
        device = "CPU" if engine == POCKET_TTS else self.omnivoice_device
        self.studio_win.device_info_var.set(f"{engine} | {device}")

    def _update_engine(self, _event=None):
        is_pocket = self.engine_var.get() == POCKET_TTS
        if is_pocket:
            self.voice_notebook.hide(self.generate_voice_tab)
            self.voice_notebook.add(self.pocket_voice_tab)
            self.omni_sliders.pack_forget()
        else:
            self.voice_notebook.hide(self.pocket_voice_tab)
            self.voice_notebook.add(self.generate_voice_tab)
            self.omni_sliders.pack(fill="x", before=self.chunk_row)
        if is_pocket and self.mp3_name_var.get() == "final_output":
            self.mp3_name_var.set("final_output_pocket")
        elif not is_pocket and self.mp3_name_var.get() == "final_output_pocket":
            self.mp3_name_var.set("final_output")
        self._update_device_label()

    def _update_voice_prompt(self, *args):
        parts = [
            self.voice_gender_var.get(),
            self.voice_age_var.get(),
            self.voice_pitch_var.get(),
            self.voice_accent_var.get(),
        ]
        self.voice_var.set(", ".join(part for part in parts if part))

    def _card(self, parent, title):
        frame = ttk.Frame(parent, style="Card.TFrame", padding=12)
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text=title, style="CardTitle.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        return frame

    def _build_layout(self):
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        sidebar = ttk.Frame(self, style="Root.TFrame")
        sidebar.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        sidebar.rowconfigure(0, weight=1)
        canvas = tk.Canvas(sidebar, height=1, bg="#14171c", highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="ns")
        scroll = ttk.Scrollbar(sidebar, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        left = ttk.Frame(canvas, style="Root.TFrame")
        panel = canvas.create_window(0, 0, anchor="nw", window=left)
        self._build_settings_card(left).pack(fill="x")
        self._build_output_card(left).pack(fill="x", pady=(12, 0))

        def size_sidebar(_event):
            width = max(480, left.winfo_reqwidth())
            height = left.winfo_reqheight()
            canvas.itemconfigure(panel, width=width)
            canvas.configure(width=width, scrollregion=(0, 0, width, height))
            if height > canvas.winfo_height():
                scroll.grid(row=0, column=1, sticky="ns")
            else:
                scroll.grid_remove()
                canvas.yview_moveto(0)

        left.bind("<Configure>", size_sidebar)
        canvas.bind("<Configure>", size_sidebar)

        def scroll_sidebar(event):
            if isinstance(event.widget, (ttk.Combobox, tk.Scale)):
                return
            if str(event.widget).startswith(str(sidebar)) and scroll.winfo_ismapped():
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

        self.studio_win.bind("<MouseWheel>", scroll_sidebar, add="+")
        self._build_text_card(self).grid(row=0, column=1, sticky="nsew")
        self._build_controls_card(self).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(12, 0))

    def _build_output_card(self, parent):
        frame = self._card(parent, "Output")
        folder = ttk.Frame(frame, style="Card.TFrame")
        folder.grid(row=1, column=0, sticky="ew")
        folder.columnconfigure(1, weight=1)
        ttk.Label(folder, text="Folder", style="Body.TLabel").grid(row=0, column=0, padx=(0, 8))
        ttk.Entry(folder, textvariable=self.output_dir_var).grid(row=0, column=1, sticky="ew")
        ttk.Button(folder, text="Browse", command=self.browse_output_dir).grid(row=0, column=2, padx=(8, 0))
        ttk.Button(folder, text="Open", command=self.open_output_folder).grid(row=0, column=3, padx=(6, 0))

        options = ttk.Frame(frame, style="Card.TFrame")
        options.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        options.columnconfigure(3, weight=1)
        ttk.Checkbutton(options, text="Overwrite WAVs", variable=self.overwrite_existing_var).grid(row=0, column=0)
        ttk.Checkbutton(options, text="Combine MP3", variable=self.combine_mp3_var).grid(row=0, column=1, padx=10)
        ttk.Label(options, text="Name", style="Info.TLabel").grid(row=0, column=2, padx=(0, 6))
        ttk.Entry(options, textvariable=self.mp3_name_var, width=17).grid(row=0, column=3, sticky="ew")
        return frame

    def _build_text_card(self, parent):
        frame = self._card(parent, "Book text")
        actions = ttk.Frame(frame, style="Card.TFrame")
        actions.grid(row=0, column=0, sticky="e", pady=(0, 8))
        ttk.Button(actions, text="Load PDF / EPUB / TXT", command=self.load_text).pack(side="left")
        ttk.Button(actions, text="Export sentence", command=self.export_sentence).pack(side="left", padx=(6, 0))
        frame.rowconfigure(1, weight=1)

        text_frame = ttk.Frame(frame, style="Card.TFrame")
        text_frame.grid(row=1, column=0, sticky="nsew")
        text_frame.columnconfigure(0, weight=1)
        text_frame.rowconfigure(0, weight=1)

        self.text_input = tk.Text(
            text_frame,
            wrap="word",
            height=5, width=1, undo=True, spacing2=3, spacing3=5,
            bg="#15191f",
            fg="#e6e6e6",
            insertbackground="#e6e6e6",
            relief="flat",
            padx=10,
            pady=10,
            font=("Segoe UI", 11), selectbackground="#39566b", highlightthickness=0
        )
        self.text_input.grid(row=0, column=0, sticky="nsew")

        scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=self.text_input.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.text_input.configure(yscrollcommand=scrollbar.set)

        return frame

    def _build_settings_card(self, parent):
        frame = self._card(parent, "Narrator")
        body = ttk.Frame(frame, style="Card.TFrame")
        body.grid(row=1, column=0, sticky="nsew")

        engine_row = ttk.Frame(frame, style="Card.TFrame")
        engine_row.grid(row=0, column=0, sticky="e", pady=(0, 8))
        ttk.Label(engine_row, text="Engine", style="Info.TLabel").pack(side="left", padx=(0, 8))
        self.engine_picker = ttk.Combobox(
            engine_row, textvariable=self.engine_var, values=(OMNIVOICE, POCKET_TTS), state="readonly"
        )
        self.engine_picker.pack(side="left")
        self.engine_picker.bind("<<ComboboxSelected>>", self._update_engine)

        self.voice_notebook = ttk.Notebook(body, style="Voice.TNotebook")
        self.voice_notebook.pack(fill="x", pady=(0, 8))
        self.clone_voice_tab = ttk.Frame(self.voice_notebook, style="Card.TFrame", padding=10)
        self.generate_voice_tab = ttk.Frame(self.voice_notebook, style="Card.TFrame", padding=10)
        self.pocket_voice_tab = ttk.Frame(self.voice_notebook, style="Card.TFrame", padding=10)
        self.voice_notebook.add(self.clone_voice_tab, text="Clone")
        self.voice_notebook.add(self.generate_voice_tab, text="Generate")
        self.voice_notebook.add(self.pocket_voice_tab, text="Presets")
        self.voice_notebook.select(self.clone_voice_tab)

        ttk.Label(self.pocket_voice_tab, text="English voice", style="Body.TLabel").pack(side="left", padx=(0, 8))
        ttk.Combobox(
            self.pocket_voice_tab, textvariable=self.pocket_preset_var,
            values=PocketVoice.PRESET_VOICES, state="readonly"
        ).pack(side="left")

        self.clone_voice_tab.columnconfigure(0, weight=1)
        ttk.Label(self.clone_voice_tab, text="Reference audio (.wav/.mp3)", style="Body.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
        )
        ttk.Entry(self.clone_voice_tab, textvariable=self.ref_audio_var).grid(row=1, column=0, sticky="ew")
        ref_buttons = ttk.Frame(self.clone_voice_tab, style="Card.TFrame")
        ref_buttons.grid(row=1, column=1, padx=(8, 0))
        ttk.Button(ref_buttons, text="Browse", command=self.browse_ref_file).pack(side="left")
        ttk.Button(ref_buttons, text="Clip 30s", command=self.clip_ref_audio).pack(side="left", padx=(4, 0))

        profile_frame = self.generate_voice_tab
        profile_frame.columnconfigure(0, weight=1)
        profile_frame.columnconfigure(1, weight=1)

        fields = [
            ("Gender", self.voice_gender_var), ("Age", self.voice_age_var),
            ("Pitch", self.voice_pitch_var), ("Accent", self.voice_accent_var),
        ]
        for index, (label, variable) in enumerate(fields):
            row, column = divmod(index, 2)
            field = ttk.Frame(profile_frame, style="Card.TFrame")
            field.grid(row=row, column=column, sticky="ew", padx=4, pady=2)
            field.columnconfigure(1, weight=1)
            ttk.Label(field, text=label, style="Info.TLabel", width=7).grid(row=0, column=0, sticky="w")
            ttk.Combobox(
                field, textvariable=variable, values=VOICE_DESIGN_OPTIONS[label], state="readonly", width=18
            ).grid(row=0, column=1, sticky="ew")

        # Parameter Sliders section - Compact side-by-side gridding
        params_frame = ttk.Frame(body, style="Card.TFrame", padding=(0, 8, 0, 8))
        params_frame.pack(fill="x", expand=True)
        ttk.Label(params_frame, text="Speech settings", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 6))

        sliders_row = ttk.Frame(params_frame, style="Card.TFrame")
        self.omni_sliders = sliders_row
        sliders_row.pack(fill="x")
        for i in range(3):
            sliders_row.columnconfigure(i, weight=1, uniform="slider")

        numeric_fields = [
            ("Temp", self.temp_var, 0.1, 2.0, 0.1),
            ("Steps", self.steps_var, 4, 32, 1),
            ("Speed", self.speed_var, 0.5, 2.0, 0.05),
        ]
        for col, (label, variable, min_val, max_val, res) in enumerate(numeric_fields):
            field = ttk.Frame(sliders_row, style="Card.TFrame")
            field.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0))
            field.columnconfigure(1, weight=1)
            ttk.Label(field, text=label, style="Body.TLabel", width=6).grid(row=0, column=0, sticky="w")
            tk.Scale(
                field,
                from_=min_val,
                to=max_val,
                resolution=res,
                orient="horizontal",
                variable=variable,
                bg="#20242b",
                fg="#e6e6e6",
                highlightthickness=0,
                troughcolor="#14171c",
                width=9, relief="flat", sliderrelief="flat", sliderlength=16, activebackground="#b4e66c",
                length=90
            ).grid(row=0, column=1, sticky="ew")

        # Sentences per generation: OmniVoice renders up to ~30s per pass and
        # splits anything longer into ~15s pieces internally.
        chunk_row = ttk.Frame(params_frame, style="Card.TFrame", padding=(0, 6, 0, 0))
        self.chunk_row = chunk_row
        chunk_row.pack(fill="x")
        chunk_row.columnconfigure(1, weight=1)
        ttk.Label(chunk_row, text="Sentences / chunk", style="Body.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 6))
        tk.Scale(
            chunk_row,
            from_=1,
            to=10,
            resolution=1,
            orient="horizontal",
            variable=self.chunk_size_var,
            bg="#20242b",
            fg="#e6e6e6",
            highlightthickness=0,
            troughcolor="#14171c",
            width=9, relief="flat", sliderrelief="flat", sliderlength=16, activebackground="#b4e66c",
        ).grid(row=0, column=1, sticky="ew")

        preview = ttk.Frame(body, style="Card.TFrame")
        preview.pack(fill="x", pady=(4, 0))
        self.sample_btn = ttk.Button(preview, text="Sample", command=self.generate_quick_sample)
        self.sample_btn.pack(side="left")
        ttk.Button(preview, text="Stop sample", command=self.stop_sample).pack(side="left", padx=6)
        self.save_sample_btn = ttk.Button(preview, text="Save Sample", command=self.save_sample)
        self.save_sample_btn.pack(side="left")
        return frame

    def _build_controls_card(self, parent):
        frame = ttk.Frame(parent, style="Card.TFrame", padding=12)
        frame.columnconfigure(0, weight=1)
        status = ttk.Label(frame, textvariable=self.status_var, style="Status.TLabel", wraplength=600)
        status.grid(row=0, column=0, sticky="w", padx=(0, 10))
        ttk.Button(frame, text="Stop", style="Danger.TButton", command=self.stop_generation).grid(row=0, column=1)
        self.generate_btn = ttk.Button(frame, text="Generate", style="Success.TButton", command=self.start_generation)
        self.generate_btn.grid(row=0, column=2, padx=(8, 0))
        info = ttk.Label(frame, textvariable=self.sentence_info_var, style="Info.TLabel", wraplength=850)
        info.grid(row=1, column=0, columnspan=3, sticky="w")
        self.progress_bar = ttk.Progressbar(frame, mode="determinate", maximum=1)
        self.progress_bar.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        return frame

    def _get_text(self):
        return self.text_input.get("1.0", "end-1c")

    def _set_text(self, value):
        self.text_input.delete("1.0", "end")
        self.text_input.insert("1.0", value)

    def _ui(self, callback, *args, **kwargs):
        self.after(0, lambda: callback(*args, **kwargs))

    def _set_status(self, text):
        self._ui(self.status_var.set, text)

    def _set_sentence_info(self, text):
        self._ui(self.sentence_info_var.set, text)

    def _set_progress(self, value, maximum):
        self._ui(self.progress_bar.configure, maximum=max(maximum, 1), value=value)

    def _set_progress_mode(self, mode):
        def cb():
            self.progress_bar.configure(mode=mode)
            if mode == "indeterminate":
                self.progress_bar.start(10)
            else:
                self.progress_bar.stop()
                self.progress_bar.configure(value=0, maximum=1)
        self._ui(cb)

    def _set_synthesis_controls(self, enabled):
        state = "normal" if enabled else "disabled"
        self.studio_win.hf_button.configure(state=state)
        for button in (self.generate_btn, self.sample_btn, self.save_sample_btn):
            button.configure(state=state)
        self.engine_picker.configure(state="readonly" if enabled else "disabled")

    def browse_ref_file(self):
        filename = filedialog.askopenfilename(title="Select Reference Audio", filetypes=[("Audio Files", "*.wav *.mp3"), ("All Files", "*.*")])
        if filename:
            self.ref_audio_var.set(filename)

    def clip_ref_audio(self):
        input_path = self.ref_audio_var.get().strip()
        if not input_path or not os.path.exists(input_path):
            messagebox.showerror("Error", "Please select a valid reference audio file first.")
            return

        initial_dir = os.path.dirname(input_path)
        base_name = os.path.splitext(os.path.basename(input_path))[0]
        suggested_name = f"{base_name}_clipped.wav"

        output_path = filedialog.asksaveasfilename(
            title="Save Clipped Reference Audio",
            initialdir=initial_dir,
            initialfile=suggested_name,
            filetypes=[("WAV Audio", "*.wav"), ("MP3 Audio", "*.mp3"), ("All Files", "*.*")]
        )

        if not output_path:
            return

        self._set_status("Clipping reference audio...")

        cmd = [
            "ffmpeg", "-y",
            "-i", input_path,
            "-t", "30",
            output_path
        ]

        def run_clip():
            try:
                res = subprocess.run(cmd, capture_output=True, text=True)
                if res.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                    self._ui(self.ref_audio_var.set, output_path)
                    self._set_status(f"Clipped reference saved: {os.path.basename(output_path)}")
                    self._ui(messagebox.showinfo, "Success", f"Reference audio clipped to 30s and saved to:\n{output_path}")
                else:
                    self._set_status("Clipping failed.")
                    self._ui(messagebox.showerror, "Error", f"FFmpeg clipping failed:\n{res.stderr}")
            except Exception as e:
                self._set_status("Clipping error.")
                self._ui(messagebox.showerror, "Error", f"An error occurred while clipping:\n{e}")

        threading.Thread(target=run_clip, daemon=True).start()

    def browse_output_dir(self):
        directory = filedialog.askdirectory(title="Select Output Directory")
        if directory:
            self.output_dir_var.set(directory)

    def load_text(self):
        file_path = filedialog.askopenfilename(title="Select Document", filetypes=[("Documents", "*.pdf *.txt *.epub"), ("All Files", "*.*")])
        if not file_path:
            return

        try:
            self._set_text(audiobook.load_document(file_path))
            self.status_var.set(f"Loaded text from {os.path.basename(file_path)}.")
        except Exception as exc:
            traceback.print_exc()
            messagebox.showerror("Load Error", f"Failed to load document:\n{exc}")
            self.status_var.set(f"Load error: {exc}")


    def export_sentence(self):
        try:
            full_text = self._get_text().strip()
            sentences = VoiceCore.split_into_sentences(full_text)
            if not sentences:
                self.status_var.set("No sentences to export.")
                return

            sentence_id = simpledialog.askinteger("Export Sentence", f"Sentence number (1-{len(sentences)}):", parent=self, minvalue=1, maxvalue=len(sentences))
            if not sentence_id:
                return
            if 1 <= sentence_id <= len(sentences):
                script_dir = os.path.dirname(os.path.abspath(__file__))
                path = os.path.join(script_dir, f"sentence_{sentence_id}.txt")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(sentences[sentence_id - 1])
                self.status_var.set(f"Sentence {sentence_id} exported.")
            else:
                self.status_var.set("Invalid sentence ID.")
        except Exception as exc:
            self.status_var.set(f"Export error: {exc}")

    def open_output_folder(self):
        output_dir = self.output_dir_var.get().strip() or os.path.dirname(os.path.abspath(__file__))
        try:
            if sys.platform == "win32":
                os.startfile(output_dir)
            else:
                webbrowser.open(f"file://{output_dir}")
        except Exception as exc:
            self.status_var.set(f"Open folder error: {exc}")

    def _confirm_download(self, sample=False):
        try:
            reference = self._get_reference_audio()
            if not sample and not self._get_text().strip():
                raise ValueError("No text found to synthesize.")
            engine = self.engine_var.get()
            cloning = engine == POCKET_TTS and bool(reference)
            if needs_download_prompt(engine, cloning):
                return self.studio_win.hugging_face(download=True, cloning=cloning)
            return True
        except ValueError as exc:
            self.status_var.set(str(exc))
            return False

    def start_generation(self):
        if not self._confirm_download():
            return
        self.stop_event.clear()
        self._set_synthesis_controls(False)
        threading.Thread(target=self._generate_speech, daemon=True).start()

    def stop_generation(self):
        self.stop_event.set()
        self.status_var.set("Stopping generation...")

    def _prepare_pocket_voice(self, ref_path):
        self._set_progress_mode("indeterminate")
        try:
            return PocketVoice.PocketVoice(ref_path, self.pocket_preset_var.get(), self._set_status)
        finally:
            self._set_progress_mode("determinate")

    def _load_omnivoice(self):
        if not VoiceCore.ensure_model_loaded(
            status_cb=self._set_status,
            progress_cb=self._set_progress_mode,
        ):
            raise RuntimeError("Failed to load OmniVoice.")

    def _generate_speech(self):
        try:
            ref_path = self._get_reference_audio()
            pocket = self.engine_var.get() == POCKET_TTS
            settings = audiobook.Settings(
                engine="pocket" if pocket else "omnivoice",
                voice=self.pocket_preset_var.get() if pocket else self.voice_var.get().strip(),
                reference=ref_path,
                transcript=SAMPLE_TEXT if ref_path and ref_path == self.saved_voice_path else None,
                speed=self.speed_var.get(),
                steps=self.steps_var.get(),
                chunk_size=self.chunk_size_var.get(),
            )
            folder = Path(self.output_dir_var.get().strip() or Path(__file__).resolve().parent)
            self._ui(self.output_dir_var.set, str(folder))
            output = None
            if self.combine_mp3_var.get():
                name = self.mp3_name_var.get().strip() or ("final_output_pocket" if pocket else "final_output")
                output = folder / (name if name.lower().endswith(".mp3") else name + ".mp3")

            def progress(done, total, message):
                self._set_progress(done, total)
                self._set_sentence_info(message)

            audiobook.render(
                self._get_text(), settings, folder, output, self.overwrite_existing_var.get(),
                self.stop_event, self._set_status, progress, self._set_progress_mode,
            )
        except Exception as exc:
            traceback.print_exc()
            self._set_status(str(exc))
        finally:
            self._ui(self._set_synthesis_controls, True)

    def generate_quick_sample(self):
        if not self._confirm_download(sample=True):
            return
        self._stop_playback()
        self.sample_stop_event.clear()
        self._set_synthesis_controls(False)

        def task():
            try:
                ref_path = self._get_reference_audio()
                if self.engine_var.get() == POCKET_TTS:
                    voice = self._prepare_pocket_voice(ref_path)
                    self._set_status("Generating Pocket TTS sample...")
                    voice.synthesize(SAMPLE_TEXT, self.last_sample_path, self.sample_stop_event)
                else:
                    is_saved_voice = bool(ref_path) and ref_path == self.saved_voice_path
                    self._load_omnivoice()
                    if self.sample_stop_event.is_set():
                        return
                    VoiceCore.synthesize_audio(
                        SAMPLE_TEXT,
                        self.last_sample_path,
                        voice=self.voice_var.get().strip(),
                        ref_audio_path=ref_path,
                        ref_text=SAMPLE_TEXT if is_saved_voice else None,
                        speed=float(self.speed_var.get()),
                        num_step=int(self.steps_var.get()),
                        seed=random.randint(0, 2**31 - 1),
                        status_cb=self._set_status,
                        prepare_ref=not is_saved_voice,
                    )
                self._ui(self._play_sample)
            except ValueError as exc:
                self._set_status(str(exc))
            except Exception as exc:
                traceback.print_exc()
                self._set_status(f"Sample error: {exc}")
            finally:
                if self.sample_stop_event.is_set():
                    self._set_status("Sample stopped.")
                self._ui(self._set_synthesis_controls, True)

        threading.Thread(target=task, daemon=True).start()

    def _play_sample(self):
        if self.sample_stop_event.is_set():
            return
        try:
            if sys.platform == "win32":
                import winsound
                winsound.PlaySound(self.last_sample_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
            else:
                self._sample_proc = subprocess.Popen(
                    ["aplay", self.last_sample_path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            self.status_var.set("Playing sample... Save Sample to use it as reference audio.")
        except (OSError, RuntimeError) as exc:
            self.status_var.set(f"Sample playback error: {exc}")

    def _stop_playback(self):
        """Silently stop any sample that is currently playing."""
        try:
            if sys.platform == "win32":
                import winsound
                winsound.PlaySound(None, winsound.SND_PURGE)
            elif self._sample_proc and self._sample_proc.poll() is None:
                self._sample_proc.terminate()
        except Exception:
            pass

    def stop_sample(self):
        """Cancel sample generation or stop playback."""
        self.sample_stop_event.set()
        self._stop_playback()
        self._set_status("Sample playback stopped.")

    def save_sample(self):
        """Keep the last auditioned sample and set it as the clone reference."""
        if not os.path.exists(self.last_sample_path):
            messagebox.showinfo("Save Sample", "Generate a sample first (click 'Sample').")
            return
        out_dir = self.output_dir_var.get().strip() or os.path.dirname(os.path.abspath(__file__))
        saved_path = os.path.join(out_dir, "saved_voice.wav")
        try:
            shutil.copyfile(self.last_sample_path, saved_path)
        except OSError as exc:
            messagebox.showerror("Save Sample", f"Could not save voice: {exc}")
            return
        # Point the reference-audio field at the saved clip; generation will clone
        # it for every sentence, so the whole book uses this exact voice.
        self.saved_voice_path = saved_path
        self.ref_audio_var.set(saved_path)
        self.voice_notebook.select(self.clone_voice_tab)
        self._set_status(f"Voice saved. The book will now use this voice: {os.path.basename(saved_path)}")



class VoiceCloneStudioWindow(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Voice Clone Studio")
        self.geometry("1140x760")
        self.minsize(1000, 600)
        self.configure(bg="#14171c")

        self.device_info_var = tk.StringVar(value="Active Device: Detecting...")

        self._configure_theme()
        self._build_layout()

        # Start device detection
        threading.Thread(target=self._detect_device, daemon=True).start()

    def _configure_theme(self):
        style = ttk.Style(self)
        style.theme_use("clam")

        surface = "#20242b"
        field = "#15191f"
        border = "#414957"
        text = "#f0f3f7"
        muted = "#b3becb"
        accent = "#b4e66c"
        style.configure(".", font=("Segoe UI", 10))
        style.configure("Root.TFrame", background="#14171c")
        style.configure("Card.TFrame", background=surface)
        style.configure("Title.TLabel", background="#14171c", foreground=accent, font=("Segoe UI", 17, "bold"))
        style.configure("Sub.TLabel", background="#14171c", foreground=muted)
        style.configure("CardTitle.TLabel", background=surface, foreground=text, font=("Segoe UI", 11, "bold"))
        style.configure("Body.TLabel", background=surface, foreground=text)
        style.configure("Info.TLabel", background=surface, foreground=muted, font=("Segoe UI", 9))
        style.configure("Status.TLabel", background=surface, foreground=accent, font=("Segoe UI", 10, "bold"))

        for widget in ("TEntry", "TCombobox"):
            style.configure(widget, fieldbackground=field, foreground=text, insertcolor=text, padding=5,
                            background=border, arrowcolor=text, bordercolor=border, lightcolor=field, darkcolor=field)
            style.map(widget, bordercolor=[("focus", accent)], fieldbackground=[("readonly", field)],
                      foreground=[("readonly", text)])
        self.option_add("*TCombobox*Listbox.background", field)
        self.option_add("*TCombobox*Listbox.foreground", text)
        style.configure("TCheckbutton", background=surface, foreground=text, indicatorbackground=field)
        style.map("TCheckbutton", background=[("active", surface)], indicatorbackground=[("selected", accent)])
        style.configure("TButton", padding=(12, 5), relief="flat", borderwidth=0)
        for name, normal, hover, foreground in (
            ("TButton", "#343c47", "#445060", text),
            ("Success.TButton", accent, "#c6f58b", field),
            ("Danger.TButton", "#482c34", "#653844", "#ffb9bc"),
        ):
            style.configure(name, background=normal, foreground=foreground)
            style.map(name, background=[("disabled", "#303640"), ("pressed", border), ("active", hover)],
                      foreground=[("disabled", "#939eaa")])
        style.configure("Success.TButton", padding=(24, 5), font=("Segoe UI", 10, "bold"))
        style.configure("Horizontal.TProgressbar", troughcolor=field, background=accent, thickness=7,
                        bordercolor=field, lightcolor=accent, darkcolor=accent)
        style.configure("Vertical.TScrollbar", background=border, troughcolor=field, arrowcolor=muted,
                        bordercolor=field, lightcolor=field, darkcolor=field)
        style.configure("Voice.TNotebook", background=surface, borderwidth=0, tabmargins=0)
        tab_padding = (16, 5)
        style.configure("Voice.TNotebook.Tab", padding=tab_padding, background="#303640", foreground=muted,
                        bordercolor=surface, lightcolor=surface, darkcolor=surface)
        # Clam otherwise overrides the padding when a tab becomes selected.
        style.map("Voice.TNotebook.Tab", padding=[("selected", tab_padding)],
                  background=[("selected", "#384733"), ("active", border)],
                  foreground=[("selected", accent), ("active", text)])

    def _build_layout(self):
        root_frame = ttk.Frame(self, style="Root.TFrame", padding=14)
        root_frame.pack(fill="both", expand=True)
        root_frame.columnconfigure(0, weight=1)
        root_frame.rowconfigure(1, weight=1)

        # Header
        header = ttk.Frame(root_frame, style="Root.TFrame")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Voice Clone Studio", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, textvariable=self.device_info_var, style="Sub.TLabel").grid(row=0, column=1, sticky="e")
        self.hf_button = ttk.Button(header, text="Hugging Face", command=self.hugging_face)
        self.hf_button.grid(row=0, column=2, padx=(12, 0))

        self.audiobook_tab = AudiobookTab(root_frame, self)
        self.audiobook_tab.grid(row=1, column=0, sticky="nsew")

    def hugging_face(self, download=False, cloning=False):
        dialog = HuggingFaceDialog(self, download, cloning)
        self.wait_window(dialog)
        if dialog.accepted and not download:
            self.audiobook_tab.status_var.set("Hugging Face token saved.")
        return dialog.accepted

    def _detect_device(self):
        try:
            device_str = VoiceCore.get_active_device()
        except Exception:
            device_str = "CPU"
        self.after(0, lambda: self.audiobook_tab.set_omnivoice_device(device_str))


def main():
    app = VoiceCloneStudioWindow()
    app.mainloop()


if __name__ == "__main__":
    main()
