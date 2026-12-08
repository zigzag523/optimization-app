# -*- coding: utf-8 -*-
"""PC BOOST KIT — a cautious Windows diagnostics and maintenance helper.

This app intentionally avoids registry tweaks, disabling security features,
forced driver changes, and promises of guaranteed FPS/ping improvements.
"""
from __future__ import annotations

import ctypes
import datetime as _dt
import locale
import os
import platform
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP_NAME = "PC BOOST KIT"
APP_VERSION = "1.0.0"
BG = "#0b1220"
PANEL = "#121d30"
PANEL_ALT = "#17243a"
TEXT = "#e8eef8"
MUTED = "#9aabc2"
ACCENT = "#55aaff"
GREEN = "#69d6a2"


def _windows_only() -> bool:
    return os.name == "nt"


def _cpu_name() -> str:
    try:
        import winreg  # type: ignore
        key_path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
            value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            return str(value).strip()
    except Exception:
        return platform.processor() or "Не удалось определить"


def _memory_stats() -> tuple[float, float]:
    """Return used and total physical memory in GiB on Windows."""
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]
    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx завершился ошибкой")
    gib = 1024 ** 3
    total = status.ullTotalPhys / gib
    used = (status.ullTotalPhys - status.ullAvailPhys) / gib
    return used, total


def system_summary() -> dict[str, str]:
    drive = os.environ.get("SystemDrive", "C:") + "\\"
    try:
        usage = shutil.disk_usage(drive)
        disk_text = f"{usage.free / (1024 ** 3):.1f} ГБ свободно из {usage.total / (1024 ** 3):.1f} ГБ"
    except Exception:
        disk_text = "Не удалось определить"
    try:
        used, total = _memory_stats()
        ram_text = f"{used:.1f} / {total:.1f} ГБ занято"
    except Exception:
        ram_text = "Не удалось определить"
    return {
        "ОС": f"{platform.system()} {platform.release()} ({platform.version()})",
        "Процессор": _cpu_name(),
        "Оперативная память": ram_text,
        "Системный диск": disk_text,
        "Архитектура": platform.machine(),
        "Имя компьютера": platform.node(),
        "Время проверки": _dt.datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
    }


def startup_entries() -> list[tuple[str, str, str]]:
    """Read common Run registry keys. This function never changes them."""
    if not _windows_only():
        return []
    import winreg  # type: ignore
    locations = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", "Текущий пользователь"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", "Все пользователи"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "Все пользователи (32-bit)"),
    ]
    result: list[tuple[str, str, str]] = []
    for root, path, scope in locations:
        try:
            with winreg.OpenKey(root, path) as key:
                index = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(key, index)
                        result.append((scope, str(name), str(value)))
                        index += 1
                    except OSError:
                        break
        except OSError:
            continue
    return result


def clean_user_temp() -> tuple[int, int, int]:
    """Remove contents of the current user's TEMP folder only; skip locked items."""
    temp_path = os.path.abspath(tempfile.gettempdir())
    profile = os.path.abspath(os.environ.get("USERPROFILE", os.path.expanduser("~")))
    try:
        if os.path.commonpath([temp_path, profile]).lower() != profile.lower():
            raise RuntimeError("Папка TEMP расположена вне профиля пользователя. Очистка отменена для безопасности.")
    except ValueError:
        raise RuntimeError("Не удалось безопасно проверить путь TEMP. Очистка отменена.")
    if temp_path in (os.path.abspath(os.path.splitdrive(temp_path)[0] + os.sep), profile):
        raise RuntimeError("Недопустимый путь TEMP. Очистка отменена.")

    removed_files = 0
    removed_dirs = 0
    skipped = 0
    with os.scandir(temp_path) as entries:
        items = list(entries)
    for entry in items:
        path = entry.path
        try:
            if entry.is_symlink():
                os.unlink(path)
                removed_files += 1
            elif entry.is_dir(follow_symlinks=False):
                shutil.rmtree(path)
                removed_dirs += 1
            elif entry.is_file(follow_symlinks=False):
                os.remove(path)
                removed_files += 1
            else:
                skipped += 1
        except (PermissionError, OSError):
            skipped += 1
    return removed_files, removed_dirs, skipped


def network_check() -> str:
    """Run a basic, read-only connectivity check against Cloudflare DNS."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    command = ["ping", "-n", "4", "-w", "1500", "1.1.1.1"]
    completed = subprocess.run(command, capture_output=True, timeout=12, creationflags=flags)
    raw_output = completed.stdout + b"\n" + completed.stderr
    # Windows console tools commonly use the OEM code page for redirected output.
    try:
        oem_code_page = ctypes.windll.kernel32.GetOEMCP()
        encoding = f"cp{oem_code_page}" if oem_code_page else locale.getpreferredencoding(False)
    except Exception:
        encoding = locale.getpreferredencoding(False) or "utf-8"
    try:
        output = raw_output.decode(encoding, errors="replace").strip()
    except LookupError:
        output = raw_output.decode("utf-8", errors="replace").strip()
    if not output:
        output = "Команда ping не вернула текстовый результат."
    return f"Проверка связи с 1.1.1.1\nКод завершения: {completed.returncode}\n\n{output}\n\nПримечание: это базовый тест доступности узла, а не измерение качества всех игровых серверов."


def open_windows_security() -> None:
    os.startfile("windowsdefender:")  # type: ignore[attr-defined]


def open_task_manager() -> None:
    subprocess.Popen(["taskmgr.exe"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class PCBoostApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} — {APP_VERSION}")
        self.geometry("1080x720")
        self.minsize(900, 620)
        self.configure(bg=BG)
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.last_network_result = "Проверка ещё не выполнялась."
        self.log_lines: list[str] = []
        self._setup_style()
        self._build_layout()
        self.show_page("Главная")
        self.after(150, self._process_events)

    def _setup_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 23, "bold"))
        style.configure("Section.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 12, "bold"))
        style.configure("CardValue.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 14, "bold"))
        style.configure("TButton", font=("Segoe UI", 10), padding=(12, 9))
        style.configure("Accent.TButton", background="#1769aa", foreground="#ffffff", borderwidth=0)
        style.map("Accent.TButton", background=[("active", "#2484d4"), ("disabled", "#34445b")])
        style.configure("Treeview", background=PANEL_ALT, fieldbackground=PANEL_ALT, foreground=TEXT, rowheight=28, borderwidth=0)
        style.configure("Treeview.Heading", background="#20324c", foreground=TEXT, font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", "#245b8c")])

    def _build_layout(self) -> None:
        shell = tk.Frame(self, bg=BG)
        shell.pack(fill="both", expand=True)
        side = tk.Frame(shell, bg="#0e192b", width=220)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        brand = tk.Frame(side, bg="#0e192b")
        brand.pack(fill="x", padx=20, pady=(24, 26))
        tk.Label(brand, text="PC BOOST", bg="#0e192b", fg=TEXT, font=("Segoe UI", 19, "bold")).pack(anchor="w")
        tk.Label(brand, text="KIT  ·  WINDOWS TOOL", bg="#0e192b", fg=ACCENT, font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(3, 0))
        self.nav_buttons: dict[str, tk.Button] = {}
        for name, symbol in [("Главная", "⌂"), ("Диагностика", "◉"), ("Инструменты", "⚙"), ("Автозагрузка", "▤"), ("О программе", "i")]:
            button = tk.Button(side, text=f"  {symbol}    {name}", anchor="w", command=lambda n=name: self.show_page(n),
                               bg="#0e192b", fg=MUTED, activebackground="#1a2c45", activeforeground=TEXT,
                               relief="flat", bd=0, font=("Segoe UI", 10), padx=18, pady=13, cursor="hand2")
            button.pack(fill="x", padx=10, pady=2)
            self.nav_buttons[name] = button
        tk.Frame(side, bg="#22334b", height=1).pack(fill="x", padx=18, pady=(20, 12))
        tk.Label(side, text="Безопасные действия\nбез скрытых системных твиков", justify="left", bg="#0e192b", fg=MUTED,
                 font=("Segoe UI", 8), padx=20).pack(anchor="w")
        tk.Label(side, text=f"Версия {APP_VERSION}", bg="#0e192b", fg="#6f829e", font=("Segoe UI", 8)).pack(side="bottom", anchor="w", padx=20, pady=18)

        main = tk.Frame(shell, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        self.header = tk.Frame(main, bg=BG)
        self.header.pack(fill="x", padx=30, pady=(24, 10))
        self.page_title = ttk.Label(self.header, text="Главная", style="Title.TLabel")
        self.page_title.pack(anchor="w")
        self.page_subtitle = ttk.Label(self.header, text="Инструменты обслуживания и диагностики Windows", style="Muted.TLabel")
        self.page_subtitle.pack(anchor="w", pady=(4, 0))
        self.content = tk.Frame(main, bg=BG)
        self.content.pack(fill="both", expand=True, padx=30, pady=(10, 18))
        self.status_var = tk.StringVar(value="Готово")
        footer = tk.Frame(main, bg="#0e192b", height=30)
        footer.pack(fill="x", side="bottom")
        tk.Label(footer, textvariable=self.status_var, bg="#0e192b", fg=MUTED, font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=18, pady=7)

    def _card(self, parent: tk.Widget, title: str, value: str, detail: str = "") -> tk.Frame:
        card = tk.Frame(parent, bg=PANEL, padx=17, pady=15, highlightthickness=1, highlightbackground="#22334b")
        tk.Label(card, text=title.upper(), bg=PANEL, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        tk.Label(card, text=value, bg=PANEL, fg=TEXT, font=("Segoe UI", 13, "bold"), wraplength=250, justify="left").pack(anchor="w", pady=(9, 3))
        if detail:
            tk.Label(card, text=detail, bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=250, justify="left").pack(anchor="w")
        return card

    def _button(self, parent: tk.Widget, text: str, command, accent: bool = False) -> ttk.Button:
        return ttk.Button(parent, text=text, command=command, style="Accent.TButton" if accent else "TButton")

    def show_page(self, name: str) -> None:
        for key, button in self.nav_buttons.items():
            button.configure(bg="#1b3554" if key == name else "#0e192b", fg=TEXT if key == name else MUTED)
        for child in self.content.winfo_children():
            child.destroy()
        self.page_title.configure(text=name)
        self.page_subtitle.configure(text={
            "Главная": "Краткая информация о компьютере и быстрый доступ к функциям",
            "Диагностика": "Соберите базовую информацию и проверьте доступность сети",
            "Инструменты": "Очистка пользовательских временных файлов и системные разделы Windows",
            "Автозагрузка": "Только просмотр записей автозапуска — ничего не отключается автоматически",
            "О программе": "Назначение программы, ограничения и контакты поддержки продавца",
        }.get(name, ""))
        if name == "Главная":
            self._page_home()
        elif name == "Диагностика":
            self._page_diagnostics()
        elif name == "Инструменты":
            self._page_tools()
        elif name == "Автозагрузка":
            self._page_startup()
        else:
            self._page_about()

    def _page_home(self) -> None:
        summary = system_summary()
        hero = tk.Frame(self.content, bg=PANEL, padx=22, pady=20, highlightthickness=1, highlightbackground="#22334b")
        hero.pack(fill="x", pady=(0, 16))
        tk.Label(hero, text="Ваш ПК — под контролем", bg=PANEL, fg=TEXT, font=("Segoe UI", 18, "bold")).pack(anchor="w")
        tk.Label(hero, text="Проверьте основные параметры, найдите проблемы и используйте понятные инструменты Windows.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=700, justify="left").pack(anchor="w", pady=(7, 14))
        self._button(hero, "Запустить быструю диагностику", lambda: self.show_page("Диагностика"), True).pack(anchor="w")
        grid = tk.Frame(self.content, bg=BG)
        grid.pack(fill="x")
        cards = [
            ("Операционная система", f"{platform.system()} {platform.release()}", "Совместимо с Windows 10/11"),
            ("Процессор", summary["Процессор"], "Название из системных сведений"),
            ("Оперативная память", summary["Оперативная память"], "Текущий объём использования"),
            ("Системный диск", summary["Системный диск"], "Свободное место на диске Windows"),
        ]
        for index, (title, value, detail) in enumerate(cards):
            card = self._card(grid, title, value, detail)
            card.grid(row=index // 2, column=index % 2, sticky="nsew", padx=(0 if index % 2 == 0 else 8, 0), pady=7)
            grid.grid_columnconfigure(index % 2, weight=1)
        note = tk.Frame(self.content, bg="#172a36", padx=15, pady=12)
        note.pack(fill="x", pady=(15, 0))
        tk.Label(note, text="Важно", bg="#172a36", fg=GREEN, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(note, text="Программа не обещает фиксированный прирост FPS или снижение пинга. Результат зависит от комплектующих, игры, драйверов и сети.",
                 bg="#172a36", fg=TEXT, font=("Segoe UI", 9), wraplength=730, justify="left").pack(anchor="w", pady=(4, 0))

    def _page_diagnostics(self) -> None:
        self._section(self.content, "Сведения о компьютере", "Получить актуальные параметры Windows, процессора, памяти и диска.")
        row = tk.Frame(self.content, bg=BG)
        row.pack(fill="x", pady=(8, 12))
        self._button(row, "Обновить сведения", self._refresh_diagnostics, True).pack(side="left")
        self._button(row, "Сохранить отчёт", self.save_report).pack(side="left", padx=8)
        self.diag_text = self._text_box(self.content, height=10)
        self._fill_summary()
        self._section(self.content, "Проверка сети", "Базовый тест доступности публичного DNS-узла 1.1.1.1.")
        controls = tk.Frame(self.content, bg=BG)
        controls.pack(fill="x", pady=(8, 8))
        self._button(controls, "Проверить соединение", self._start_network_check, True).pack(side="left")
        self.network_text = self._text_box(self.content, height=8)
        self._set_text(self.network_text, self.last_network_result)

    def _page_tools(self) -> None:
        self._section(self.content, "Очистка временных файлов", "Удаляет содержимое только временной папки текущего пользователя. Занятые файлы будут пропущены.")
        box = tk.Frame(self.content, bg=PANEL, padx=18, pady=16, highlightthickness=1, highlightbackground="#22334b")
        box.pack(fill="x", pady=(10, 14))
        tk.Label(box, text="Перед очисткой закройте программы, которые сейчас устанавливаются или обновляются.", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9), wraplength=680, justify="left").pack(anchor="w", pady=(0, 12))
        self._button(box, "Очистить временные файлы пользователя", self._confirm_clean, True).pack(anchor="w")
        self._section(self.content, "Инструменты Windows", "Открывает штатные разделы Windows. Настройки меняются только самим пользователем.")
        tools = tk.Frame(self.content, bg=BG)
        tools.pack(fill="x", pady=(10, 0))
        self._button(tools, "Открыть Безопасность Windows", self._open_security).grid(row=0, column=0, sticky="w", padx=(0, 10), pady=6)
        self._button(tools, "Открыть Диспетчер задач", self._open_task_manager).grid(row=0, column=1, sticky="w", pady=6)
        self._button(tools, "Параметры питания Windows", lambda: self._open_uri("ms-settings:powersleep")).grid(row=1, column=0, sticky="w", padx=(0, 10), pady=6)
        self._button(tools, "Параметры приложений", lambda: self._open_uri("ms-settings:appsfeatures")).grid(row=1, column=1, sticky="w", pady=6)

    def _page_startup(self) -> None:
        self._section(self.content, "Программы автозагрузки", "Список формируется из стандартных разделов реестра Windows. Удаление и отключение записей не выполняется.")
        controls = tk.Frame(self.content, bg=BG)
        controls.pack(fill="x", pady=(8, 10))
        self._button(controls, "Обновить список", self._load_startup, True).pack(side="left")
        columns = ("scope", "name", "command")
        self.startup_tree = ttk.Treeview(self.content, columns=columns, show="headings", height=13)
        self.startup_tree.heading("scope", text="Область")
        self.startup_tree.heading("name", text="Название")
        self.startup_tree.heading("command", text="Команда запуска")
        self.startup_tree.column("scope", width=175, stretch=False)
        self.startup_tree.column("name", width=180, stretch=False)
        self.startup_tree.column("command", width=450, stretch=True)
        self.startup_tree.pack(fill="both", expand=True)
        self._load_startup()

    def _page_about(self) -> None:
        panel = tk.Frame(self.content, bg=PANEL, padx=22, pady=20)
        panel.pack(fill="x", pady=(0, 15))
        tk.Label(panel, text=f"{APP_NAME}  {APP_VERSION}", bg=PANEL, fg=TEXT, font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tk.Label(panel, text="Набор понятных инструментов для диагностики и базового обслуживания Windows 10/11.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 10), wraplength=700, justify="left").pack(anchor="w", pady=(7, 12))
        self._section(self.content, "Что программа делает", "• Показывает основные сведения о ПК.\n• Проверяет доступность сетевого узла.\n• Очищает содержимое TEMP текущего пользователя с пропуском занятых файлов.\n• Показывает записи автозагрузки без их изменения.\n• Открывает штатные инструменты Windows.")
        self._section(self.content, "Чего программа не обещает", "Она не гарантирует рост FPS, снижение задержки в каждой игре, удаление всех вирусов или ускорение любого компьютера. Не отключает антивирус, брандмауэр, обновления и системные службы.")
        self._section(self.content, "Поддержка", "В комплекте для продавца оставлено место, чтобы указать свой Telegram-контакт и правила поддержки перед публикацией объявления.")

    def _section(self, parent: tk.Widget, title: str, description: str) -> None:
        tk.Label(parent, text=title, bg=BG, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(7, 0))
        tk.Label(parent, text=description, bg=BG, fg=MUTED, font=("Segoe UI", 9), justify="left", wraplength=750).pack(anchor="w", pady=(4, 2))

    def _text_box(self, parent: tk.Widget, height: int = 8) -> tk.Text:
        widget = tk.Text(parent, height=height, bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT, relief="flat",
                         font=("Consolas", 9), padx=12, pady=10, wrap="word", highlightthickness=1, highlightbackground="#22334b")
        widget.pack(fill="both", expand=True, pady=(4, 10))
        widget.configure(state="disabled")
        return widget

    @staticmethod
    def _set_text(widget: tk.Text, value: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    def _fill_summary(self) -> None:
        summary = system_summary()
        self._set_text(self.diag_text, "\n".join(f"{key}: {value}" for key, value in summary.items()))

    def _refresh_diagnostics(self) -> None:
        try:
            self._fill_summary()
            self.status_var.set("Сведения обновлены")
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Не удалось получить сведения: {exc}")

    def _start_task(self, label: str, task) -> None:
        self.status_var.set(f"Выполняется: {label}…")
        def worker() -> None:
            try:
                result = task()
                self.events.put(("done", (label, result, None)))
            except Exception as exc:
                self.events.put(("done", (label, None, str(exc))))
        threading.Thread(target=worker, daemon=True).start()

    def _process_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "done":
                    label, result, error = payload  # type: ignore[misc]
                    if error:
                        self.status_var.set(f"Ошибка: {label}")
                        self._add_log(f"{label}: ошибка — {error}")
                        messagebox.showerror(APP_NAME, f"{label}\n\n{error}")
                    else:
                        self.status_var.set(f"Готово: {label}")
                        self._add_log(f"{label}: {result}")
                        if label == "Проверка сети" and isinstance(result, str):
                            self.last_network_result = result
                            if hasattr(self, "network_text") and self.network_text.winfo_exists():
                                self._set_text(self.network_text, result)
                        elif label == "Очистка временных файлов" and isinstance(result, tuple):
                            files, dirs, skipped = result
                            messagebox.showinfo(APP_NAME, f"Очистка завершена.\nФайлов удалено: {files}\nПапок удалено: {dirs}\nПропущено занятых/недоступных элементов: {skipped}")
        except queue.Empty:
            pass
        self.after(150, self._process_events)

    def _add_log(self, line: str) -> None:
        self.log_lines.append(f"[{_dt.datetime.now():%H:%M:%S}] {line}")
        self.log_lines = self.log_lines[-100:]

    def _start_network_check(self) -> None:
        if hasattr(self, "network_text"):
            self._set_text(self.network_text, "Идёт проверка соединения…")
        self._start_task("Проверка сети", network_check)

    def _confirm_clean(self) -> None:
        temp_path = tempfile.gettempdir()
        approved = messagebox.askyesno(
            "Подтверждение очистки",
            "Будет очищено содержимое временной папки текущего пользователя:\n\n"
            f"{temp_path}\n\n"
            "Некоторые файлы могут быть нужны работающим приложениям; занятые элементы будут пропущены. Продолжить?",
            icon="warning",
        )
        if approved:
            self._start_task("Очистка временных файлов", clean_user_temp)

    def _load_startup(self) -> None:
        for item in self.startup_tree.get_children():
            self.startup_tree.delete(item)
        try:
            entries = startup_entries()
            for scope, name, command in entries:
                self.startup_tree.insert("", "end", values=(scope, name, command))
            self.status_var.set(f"Записей автозагрузки найдено: {len(entries)}")
            if not entries:
                self.startup_tree.insert("", "end", values=("—", "Записи не найдены", "—"))
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Не удалось прочитать автозагрузку: {exc}")

    def _open_security(self) -> None:
        try:
            open_windows_security()
            self.status_var.set("Открыта Безопасность Windows")
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Не удалось открыть Безопасность Windows: {exc}")

    def _open_task_manager(self) -> None:
        try:
            open_task_manager()
            self.status_var.set("Открыт Диспетчер задач")
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Не удалось открыть Диспетчер задач: {exc}")

    def _open_uri(self, uri: str) -> None:
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
            self.status_var.set("Открыты параметры Windows")
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Не удалось открыть раздел Windows: {exc}")

    def save_report(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Сохранить отчёт PC BOOST KIT",
            defaultextension=".txt",
            filetypes=[("Текстовый файл", "*.txt")],
            initialfile=f"PCBoost_report_{_dt.datetime.now():%Y%m%d_%H%M}.txt",
        )
        if not path:
            return
        try:
            lines = [f"{APP_NAME} {APP_VERSION}", f"Дата: {_dt.datetime.now():%d.%m.%Y %H:%M:%S}", "", "Сведения о системе:"]
            lines.extend(f"{k}: {v}" for k, v in system_summary().items())
            lines.extend(["", "Последняя проверка сети:", self.last_network_result, "", "Журнал действий:"])
            lines.extend(self.log_lines or ["Действий пока не было."])
            with open(path, "w", encoding="utf-8") as file:
                file.write("\n".join(lines))
            self.status_var.set("Отчёт сохранён")
            messagebox.showinfo(APP_NAME, f"Отчёт сохранён:\n{path}")
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Не удалось сохранить отчёт: {exc}")


if __name__ == "__main__":
    if not _windows_only():
        print("PC BOOST KIT предназначен для Windows 10/11.")
        raise SystemExit(1)
    app = PCBoostApp()
    app.mainloop()
