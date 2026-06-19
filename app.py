import hashlib
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from tkinter import (
    BooleanVar,
    Button,
    Canvas,
    Checkbutton,
    END,
    Entry,
    Frame,
    Label,
    LabelFrame,
    Listbox,
    PhotoImage,
    StringVar,
    Text,
    Tk,
    filedialog,
    messagebox,
)
from tkinter import ttk


APP_TITLE = "Extractor de Stickers"
COLORS = {
    "bg": "#0f1117",
    "surface": "#1e1f2a",
    "surface_2": "#2b2d3a",
    "border": "#3b3e52",
    "text": "#f2f3f5",
    "muted": "#b5bac1",
    "blurple": "#5865f2",
    "blurple_2": "#7983f5",
    "green": "#23a559",
    "danger": "#da373c",
    "input": "#111318",
}
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125 Safari/537.36"
)
DISCORD_WEB_SNIPPET = r"""
(() => {
  const store = window.__stickerExtractorUrls || new Set();
  window.__stickerExtractorUrls = store;

  const addUrl = (rawUrl) => {
    if (!rawUrl || typeof rawUrl !== "string") return;
    let url = rawUrl.trim().replace(/^url\(["']?/, "").replace(/["']?\)$/, "");
    if (!/^https?:\/\//i.test(url)) return;
    if (!/(cdn\.discordapp\.com|media\.discordapp\.net|discordapp\.net)/i.test(url)) return;
    if (!/\.(webp|png|gif|apng|jpe?g)(\?|$)/i.test(url)) return;
    store.add(url);
  };

  document.querySelectorAll("img[src], video[src], source[src]").forEach((node) => {
    addUrl(node.src);
  });

  document.querySelectorAll("[srcset]").forEach((node) => {
    node.srcset.split(",").forEach((part) => addUrl(part.trim().split(/\s+/)[0]));
  });

  document.querySelectorAll("[style*='url(']").forEach((node) => {
    [...node.style.cssText.matchAll(/url\(([^)]+)\)/gi)].forEach((match) => addUrl(match[1]));
  });

  const output = [...store].join("\n");
  if (!output) {
    console.log("No encontre URLs de assets visibles. Abri el panel de emojis/stickers y scrollea.");
    return;
  }

  navigator.clipboard.writeText(output)
    .then(() => console.log(`Copiadas ${store.size} URLs. Pegalas en la app Extractor de Stickers.`))
    .catch(() => console.log(output));
})();
""".strip()


@dataclass(frozen=True)
class AssetUrl:
    original: str
    normalized: str
    filename: str
    category: str


def normalize_asset_url(raw_url: str) -> str | None:
    url = raw_url.strip()
    if not url or not re.match(r"^https?://", url, re.IGNORECASE):
        return None

    parsed = urllib.parse.urlsplit(url)
    lower_path = parsed.path.lower()

    for ext in (".webp", ".png", ".gif", ".apng", ".jpg", ".jpeg"):
        idx = lower_path.find(ext)
        if idx != -1:
            clean_path = parsed.path[: idx + len(ext)]
            if ext == ".webp":
                clean_path = clean_path[: -len(".webp")] + ".png"
            return urllib.parse.urlunsplit(
                (parsed.scheme, parsed.netloc, clean_path, "", "")
            )

    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def category_for_url(url: str) -> str:
    lower = url.lower()
    if lower.endswith((".gif", ".apng")):
        return "animados"
    if "stickers" in lower or "/stickers/" in lower:
        return "stickers"
    if "emojis" in lower or "/emojis/" in lower:
        return "emojis"
    return "otros"


def filename_for_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    name = Path(urllib.parse.unquote(parsed.path)).name
    if name and "." in name:
        return sanitize_filename(name)

    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    return f"asset-{digest}.bin"


def sanitize_filename(name: str) -> str:
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(". ")
    return clean or "asset.bin"


def parse_urls(text: str) -> tuple[list[AssetUrl], int]:
    urls: list[AssetUrl] = []
    seen: set[str] = set()
    ignored = 0

    for raw in re.split(r"[\r\n\t ]+", text):
        normalized = normalize_asset_url(raw)
        if not normalized:
            if raw.strip():
                ignored += 1
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        urls.append(
            AssetUrl(
                original=raw.strip(),
                normalized=normalized,
                filename=filename_for_url(normalized),
                category=category_for_url(normalized),
            )
        )

    return urls, ignored


class DownloadWorker(threading.Thread):
    def __init__(
        self,
        assets: list[AssetUrl],
        out_dir: Path,
        overwrite: bool,
        messages: queue.Queue,
    ) -> None:
        super().__init__(daemon=True)
        self.assets = assets
        self.out_dir = out_dir
        self.overwrite = overwrite
        self.messages = messages
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        total = len(self.assets)
        ok = skipped = failed = 0

        for index, asset in enumerate(self.assets, start=1):
            if self._stop_event.is_set():
                self.messages.put(("stopped", ok, skipped, failed))
                return

            target_dir = self.out_dir / asset.category
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / asset.filename

            if target.exists() and not self.overwrite:
                skipped += 1
                self.messages.put(("log", f"Ya existe: {target.name}"))
                self.messages.put(("preview", str(target), asset.normalized))
                self.messages.put(("progress", index, total, ok, skipped, failed))
                continue

            try:
                request = urllib.request.Request(
                    asset.normalized, headers={"User-Agent": DEFAULT_USER_AGENT}
                )
                with urllib.request.urlopen(request, timeout=30) as response:
                    data = response.read()
                target.write_bytes(data)
                ok += 1
                self.messages.put(("log", f"Descargado: {asset.category}/{target.name}"))
                self.messages.put(("preview", str(target), asset.normalized))
            except (OSError, urllib.error.URLError, urllib.error.HTTPError) as exc:
                failed += 1
                self.messages.put(("log", f"ERROR: {asset.normalized} -> {exc}"))

            self.messages.put(("progress", index, total, ok, skipped, failed))
            time.sleep(0.05)

        self.messages.put(("done", ok, skipped, failed))


def paint_horizontal_gradient(canvas: Canvas, left: str, right: str) -> None:
    canvas.delete("gradient")
    width = max(canvas.winfo_width(), 1)
    height = max(canvas.winfo_height(), 1)
    left_rgb = canvas.winfo_rgb(left)
    right_rgb = canvas.winfo_rgb(right)

    for x in range(width):
        ratio = x / max(width - 1, 1)
        red = int((left_rgb[0] + (right_rgb[0] - left_rgb[0]) * ratio) / 256)
        green = int((left_rgb[1] + (right_rgb[1] - left_rgb[1]) * ratio) / 256)
        blue = int((left_rgb[2] + (right_rgb[2] - left_rgb[2]) * ratio) / 256)
        color = f"#{red:02x}{green:02x}{blue:02x}"
        canvas.create_line(x, 0, x, height, fill=color, tags="gradient")
    canvas.lower("gradient")


class StickerExtractorApp:
    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        self.root.minsize(1040, 720)
        self.root.configure(bg=COLORS["bg"])

        self.urls_text: Text
        self.log_list: Listbox
        self.progress: ttk.Progressbar
        self.preview_canvas: Canvas
        self.preview_inner: Frame
        self.preview_images: list = []
        self.preview_paths: set[str] = set()
        self.status = StringVar(value="Pega tus URLs para empezar.")
        self.output_dir = StringVar(value=str(Path.cwd() / "salida"))
        self.overwrite = BooleanVar(value=False)
        self.watch_clipboard = BooleanVar(value=True)
        self.auto_download = BooleanVar(value=False)
        self.last_clipboard_text = ""
        self.worker: DownloadWorker | None = None
        self.messages: queue.Queue = queue.Queue()

        self.build_ui()
        self.root.after(150, self.poll_messages)
        self.root.after(700, self.poll_clipboard)

    def make_card(self, parent, title: str | None = None) -> Frame:
        frame = Frame(
            parent,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        if title:
            Label(
                frame,
                text=title,
                bg=COLORS["surface"],
                fg=COLORS["text"],
                font=("Segoe UI Semibold", 10),
            ).pack(anchor="w", pady=(0, 8))
        return frame

    def make_button(
        self,
        parent,
        text: str,
        command,
        variant: str = "secondary",
        width: int | None = None,
    ) -> Button:
        if variant == "primary":
            bg = COLORS["blurple"]
            active = COLORS["blurple_2"]
            fg = "#ffffff"
        elif variant == "danger":
            bg = COLORS["danger"]
            active = "#f23f42"
            fg = "#ffffff"
        else:
            bg = COLORS["surface_2"]
            active = COLORS["border"]
            fg = COLORS["text"]

        return Button(
            parent,
            text=text,
            command=command,
            width=width,
            bg=bg,
            fg=fg,
            activebackground=active,
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
            padx=12,
            pady=8,
        )

    def build_ui(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Discord.Horizontal.TProgressbar",
            troughcolor=COLORS["surface_2"],
            background=COLORS["blurple"],
            bordercolor=COLORS["surface_2"],
            lightcolor=COLORS["blurple"],
            darkcolor=COLORS["blurple"],
        )
        style.configure(
            "Discord.Vertical.TScrollbar",
            troughcolor=COLORS["surface"],
            background=COLORS["surface_2"],
            bordercolor=COLORS["surface"],
            arrowcolor=COLORS["muted"],
            gripcount=0,
        )

        outer = Frame(self.root, bg=COLORS["bg"], padx=18, pady=18)
        outer.pack(fill="both", expand=True)

        hero = Canvas(
            outer,
            height=118,
            bg=COLORS["blurple"],
            highlightthickness=0,
            bd=0,
        )
        hero.pack(fill="x", pady=(0, 14))
        hero.bind(
            "<Configure>",
            lambda event: paint_horizontal_gradient(
                hero, COLORS["blurple"], "#3136a4"
            ),
        )
        hero.create_text(
            28,
            30,
            text=APP_TITLE,
            anchor="nw",
            fill="#ffffff",
            font=("Segoe UI Semibold", 24),
        )
        hero.create_text(
            30,
            72,
            text="Captura URLs visibles de Discord Web, ordena assets y descarga en lote.",
            anchor="nw",
            fill="#dfe3ff",
            font=("Segoe UI", 10),
        )
        hero.create_oval(905, -60, 1120, 155, fill="#7983f5", outline="")
        hero.create_oval(810, 45, 935, 170, fill="#23a559", outline="")

        guide_frame = self.make_card(outer, "Discord Web")
        guide_frame.pack(fill="x", pady=(0, 12))

        guide_text = (
            "1. Abri Discord Web.  "
            "2. Abri emojis/stickers.  "
            "3. F12 o Ctrl+Shift+I > Console.  "
            "4. Si aparece el aviso, escribi allow pasting y Enter.  "
            "5. Pega el script."
        )
        Label(
            guide_frame,
            text=guide_text,
            anchor="w",
            justify="left",
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Segoe UI", 9),
        ).pack(
            side="left", fill="x", expand=True
        )
        self.make_button(
            guide_frame,
            "Abrir Discord Web",
            self.open_discord_web,
            variant="primary",
        ).pack(
            side="right", padx=(8, 0)
        )

        path_frame = self.make_card(outer, "Carpeta de salida")
        path_frame.pack(fill="x", pady=(0, 12))

        path_entry = Entry(
            path_frame,
            textvariable=self.output_dir,
            bg=COLORS["input"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            bd=0,
            font=("Consolas", 10),
        )
        path_entry.pack(side="left", fill="x", expand=True)

        self.make_button(path_frame, "Elegir", self.choose_output_dir).pack(
            side="left", padx=(8, 0)
        )

        body = Frame(outer, bg=COLORS["bg"])
        body.pack(fill="both", expand=True)

        input_frame = self.make_card(body, "URLs detectadas")
        input_frame.pack(side="left", fill="both", expand=True, padx=(0, 12))

        url_preview_row = Frame(input_frame, bg=COLORS["surface"])
        url_preview_row.pack(fill="both", expand=True)

        self.urls_text = Text(
            url_preview_row,
            height=12,
            wrap="none",
            undo=True,
            bg=COLORS["input"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            selectbackground=COLORS["blurple"],
            relief="flat",
            bd=0,
            font=("Consolas", 10),
            padx=10,
            pady=10,
        )
        self.urls_text.pack(side="left", fill="both", expand=True, padx=(0, 10))

        preview_card = Frame(
            url_preview_row,
            bg=COLORS["input"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            width=220,
        )
        preview_card.pack(side="right", fill="both")
        preview_card.pack_propagate(False)
        Label(
            preview_card,
            text="Imagenes descargadas",
            bg=COLORS["input"],
            fg=COLORS["muted"],
            font=("Segoe UI Semibold", 9),
        ).pack(anchor="w", padx=10, pady=(8, 4))

        preview_scroll_host = Frame(preview_card, bg=COLORS["input"])
        preview_scroll_host.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.preview_canvas = Canvas(
            preview_scroll_host,
            bg=COLORS["input"],
            highlightthickness=0,
            bd=0,
        )
        preview_scrollbar = ttk.Scrollbar(
            preview_scroll_host,
            orient="vertical",
            command=self.preview_canvas.yview,
            style="Discord.Vertical.TScrollbar",
        )
        self.preview_canvas.configure(yscrollcommand=preview_scrollbar.set)
        self.preview_canvas.pack(side="left", fill="both", expand=True)
        preview_scrollbar.pack(side="right", fill="y")
        self.preview_inner = Frame(self.preview_canvas, bg=COLORS["input"])
        self.preview_canvas.create_window((0, 0), window=self.preview_inner, anchor="nw")
        self.preview_inner.bind(
            "<Configure>",
            lambda event: self.preview_canvas.configure(
                scrollregion=self.preview_canvas.bbox("all")
            ),
        )

        controls = Frame(input_frame, bg=COLORS["surface"])
        controls.pack(fill="x", pady=(10, 0))

        self.make_button(controls, "Cargar urls.txt", self.load_urls_file).pack(
            side="left"
        )
        self.make_button(controls, "Guardar urls.txt", self.save_urls_file).pack(
            side="left", padx=(8, 0)
        )
        self.make_button(controls, "Limpiar", self.clear_urls).pack(
            side="left", padx=(8, 0)
        )
        self.make_button(
            controls, "Pegar portapapeles", self.paste_clipboard_urls
        ).pack(side="left", padx=(8, 0))
        self.make_button(
            controls,
            "Copiar script Discord Web",
            self.copy_discord_web_snippet,
            variant="primary",
        ).pack(side="left", padx=(8, 0))

        side_panel = self.make_card(body, "Acciones")
        side_panel.pack(side="right", fill="y")

        side_scroll_host = Frame(side_panel, bg=COLORS["surface"])
        side_scroll_host.pack(fill="both", expand=True)
        side_canvas = Canvas(
            side_scroll_host,
            bg=COLORS["surface"],
            highlightthickness=0,
            bd=0,
            width=168,
        )
        side_scrollbar = ttk.Scrollbar(
            side_scroll_host,
            orient="vertical",
            command=side_canvas.yview,
            style="Discord.Vertical.TScrollbar",
        )
        side_canvas.configure(yscrollcommand=side_scrollbar.set)
        side_canvas.pack(side="left", fill="both", expand=True)
        side_scrollbar.pack(side="right", fill="y")
        side_content = Frame(side_canvas, bg=COLORS["surface"])
        side_canvas.create_window((0, 0), window=side_content, anchor="nw")
        side_content.bind(
            "<Configure>",
            lambda event: side_canvas.configure(scrollregion=side_canvas.bbox("all")),
        )

        Label(
            side_content,
            text="Que hacer",
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=("Segoe UI Semibold", 10),
        ).pack(anchor="w", pady=(0, 6))
        help_text = (
            "1. Abri Discord Web.\n"
            "2. Abri stickers o emojis.\n"
            "3. Presiona F12 o Ctrl+Shift+I.\n"
            "4. Entra a la pestaña Console.\n"
            "5. Si ves el bloqueo, escribi:\n"
            "   allow pasting\n"
            "   y presiona Enter.\n"
            "6. Copia y pega el script.\n"
            "7. Espera el autopegado.\n"
            "8. Descarga.\n\n"
            "Tip: si el archivo ya existe,\n"
            "se omite para evitar -2, -3."
        )
        Label(
            side_content,
            text=help_text,
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            justify="left",
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(0, 16))

        Checkbutton(
            side_content,
            text="Autopegar",
            variable=self.watch_clipboard,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            selectcolor=COLORS["surface_2"],
            activebackground=COLORS["surface"],
            activeforeground=COLORS["text"],
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(0, 8))
        Checkbutton(
            side_content,
            text="Autodescargar",
            variable=self.auto_download,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            selectcolor=COLORS["surface_2"],
            activebackground=COLORS["surface"],
            activeforeground=COLORS["text"],
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(0, 8))
        Checkbutton(
            side_content,
            text="Sobrescribir existentes",
            variable=self.overwrite,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            selectcolor=COLORS["surface_2"],
            activebackground=COLORS["surface"],
            activeforeground=COLORS["text"],
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(0, 16))

        self.start_button = self.make_button(
            side_content,
            "Descargar",
            self.start_download,
            variant="primary",
            width=18,
        )
        self.start_button.pack(fill="x", pady=(0, 8))
        self.stop_button = self.make_button(
            side_content,
            "Detener",
            self.stop_download,
            variant="danger",
            width=18,
        )
        self.stop_button.config(state="disabled")
        self.stop_button.pack(fill="x")

        status_card = self.make_card(outer)
        status_card.pack(fill="x", pady=(12, 0))

        self.progress = ttk.Progressbar(
            status_card, mode="determinate", style="Discord.Horizontal.TProgressbar"
        )
        self.progress.pack(fill="x", pady=(0, 8))

        Label(
            status_card,
            textvariable=self.status,
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Segoe UI", 9),
        ).pack(anchor="w")

        log_frame = self.make_card(outer, "Registro")
        log_frame.pack(fill="both", expand=True, pady=(12, 0))

        self.log_list = Listbox(
            log_frame,
            height=7,
            bg=COLORS["input"],
            fg=COLORS["text"],
            selectbackground=COLORS["blurple"],
            relief="flat",
            bd=0,
            font=("Consolas", 9),
        )
        self.log_list.pack(fill="both", expand=True)

    def choose_output_dir(self) -> None:
        selected = filedialog.askdirectory(initialdir=self.output_dir.get() or str(Path.cwd()))
        if selected:
            self.output_dir.set(selected)

    def open_discord_web(self) -> None:
        webbrowser.open("https://discord.com/app")
        self.status.set("Discord Web abierto. Abri emojis/stickers y copia el script.")

    def load_urls_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Abrir urls.txt",
            filetypes=(("Archivos de texto", "*.txt"), ("Todos los archivos", "*.*")),
        )
        if not path:
            return
        self.urls_text.delete("1.0", END)
        self.urls_text.insert("1.0", Path(path).read_text(encoding="utf-8", errors="replace"))
        self.status.set(f"Cargado: {path}")

    def save_urls_file(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Guardar urls.txt",
            defaultextension=".txt",
            filetypes=(("Archivos de texto", "*.txt"), ("Todos los archivos", "*.*")),
        )
        if not path:
            return
        Path(path).write_text(self.urls_text.get("1.0", END).strip() + "\n", encoding="utf-8")
        self.status.set(f"Guardado: {path}")

    def clear_urls(self) -> None:
        self.urls_text.delete("1.0", END)
        self.log_list.delete(0, END)
        self.clear_previews()
        self.progress["value"] = 0
        self.status.set("Listo para nuevas URLs.")

    def clear_previews(self) -> None:
        for child in self.preview_inner.winfo_children():
            child.destroy()
        self.preview_images.clear()
        self.preview_paths.clear()
        self.preview_canvas.configure(scrollregion=self.preview_canvas.bbox("all"))

    def add_preview(self, path_text: str, url: str) -> None:
        path = Path(path_text)
        key = str(path.resolve())
        if key in self.preview_paths:
            return
        self.preview_paths.add(key)

        item = Frame(
            self.preview_inner,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=6,
            pady=6,
        )
        item.pack(fill="x", pady=(0, 8))

        try:
            image = PhotoImage(file=str(path))
            max_side = max(image.width(), image.height(), 1)
            factor = max(1, max_side // 72)
            if factor > 1:
                image = image.subsample(factor, factor)
            self.preview_images.append(image)
            Label(item, image=image, bg=COLORS["surface"]).pack(anchor="center")
        except Exception:
            Label(
                item,
                text="Sin vista previa",
                bg=COLORS["surface"],
                fg=COLORS["muted"],
                font=("Segoe UI", 8),
            ).pack(anchor="center")

        Label(
            item,
            text=path.name,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=("Segoe UI", 8),
            wraplength=160,
            justify="center",
        ).pack(anchor="center", pady=(5, 0))

        category = category_for_url(url)
        Label(
            item,
            text=category,
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        ).pack(anchor="center")

        self.preview_canvas.update_idletasks()
        self.preview_canvas.configure(scrollregion=self.preview_canvas.bbox("all"))
        self.preview_canvas.yview_moveto(1.0)

    def copy_discord_web_snippet(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(DISCORD_WEB_SNIPPET)
        self.root.update()
        self.status.set("Script copiado. Pegalo en la consola de Discord Web.")
        messagebox.showinfo(
            APP_TITLE,
            "Script copiado al portapapeles.\n\n"
            "En Discord Web: abri emojis/stickers y presiona F12 o Ctrl+Shift+I.\n"
            "Entra a Console.\n\n"
            "Si Chrome/Discord bloquea pegar codigo, escribi:\n"
            "allow pasting\n"
            "y presiona Enter.\n\n"
            "Despues pega el script y presiona Enter.",
        )

    def paste_clipboard_urls(self) -> bool:
        try:
            text = self.root.clipboard_get()
        except Exception:
            self.status.set("No pude leer el portapapeles.")
            return False

        assets, _ = parse_urls(text)
        if not assets:
            self.status.set("El portapapeles no tiene URLs descargables.")
            return False

        self.urls_text.delete("1.0", END)
        self.urls_text.insert("1.0", "\n".join(asset.normalized for asset in assets))
        self.status.set(f"Detectadas {len(assets)} URLs unicas desde el portapapeles.")
        return True

    def poll_clipboard(self) -> None:
        if self.watch_clipboard.get() and not self.worker:
            try:
                text = self.root.clipboard_get()
            except Exception:
                text = ""

            if text and text != self.last_clipboard_text:
                assets, _ = parse_urls(text)
                if assets:
                    self.last_clipboard_text = text
                    self.urls_text.delete("1.0", END)
                    self.urls_text.insert(
                        "1.0", "\n".join(asset.normalized for asset in assets)
                    )
                    self.status.set(
                        f"Autopegadas {len(assets)} URLs. Listo para descargar."
                    )
                    if self.auto_download.get():
                        self.start_download()

        self.root.after(1000, self.poll_clipboard)

    def start_download(self) -> None:
        text = self.urls_text.get("1.0", END)
        assets, ignored = parse_urls(text)
        if not assets:
            messagebox.showwarning(APP_TITLE, "No encontre URLs validas para descargar.")
            return

        out_dir = Path(self.output_dir.get()).expanduser()
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"No pude crear la carpeta de salida:\n{exc}")
            return

        self.log_list.delete(0, END)
        self.clear_previews()
        self.progress["maximum"] = len(assets)
        self.progress["value"] = 0
        self.status.set(f"Descargando {len(assets)} URLs unicas. Ignoradas: {ignored}.")

        self.worker = DownloadWorker(
            assets=assets,
            out_dir=out_dir,
            overwrite=self.overwrite.get(),
            messages=self.messages,
        )
        self.start_button.config(state="disabled")
        self.stop_button.config(state="normal")
        self.worker.start()

    def stop_download(self) -> None:
        if self.worker:
            self.worker.stop()
            self.status.set("Deteniendo descarga...")

    def poll_messages(self) -> None:
        while True:
            try:
                message = self.messages.get_nowait()
            except queue.Empty:
                break

            kind = message[0]
            if kind == "log":
                self.log_list.insert(END, message[1])
                self.log_list.see(END)
            elif kind == "preview":
                _, path_text, url = message
                self.add_preview(path_text, url)
            elif kind == "progress":
                _, index, total, ok, skipped, failed = message
                self.progress["value"] = index
                self.status.set(
                    f"{index}/{total} - descargados: {ok}, omitidos: {skipped}, errores: {failed}"
                )
            elif kind == "done":
                _, ok, skipped, failed = message
                self.finish_download(
                    f"Terminado. Descargados: {ok}, omitidos: {skipped}, errores: {failed}."
                )
            elif kind == "stopped":
                _, ok, skipped, failed = message
                self.finish_download(
                    f"Detenido. Descargados: {ok}, omitidos: {skipped}, errores: {failed}."
                )

        self.root.after(150, self.poll_messages)

    def finish_download(self, status: str) -> None:
        self.status.set(status)
        self.start_button.config(state="normal")
        self.stop_button.config(state="disabled")
        self.worker = None


def main() -> None:
    root = Tk()
    StickerExtractorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
