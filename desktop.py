"""S.B.STUDIO — настольное приложение (Windows, macOS, Linux).

Внутри работает тот же редактор, но:
  * окно приложения вместо браузера (системный движок: WebView2 / WebKit / Qt WebEngine);
  * сервер слушает только 127.0.0.1 на случайном порту и отвечает лишь своему окну (секретный токен);
  * «Открыть», «Сохранить», «Сохранить как» — системные окна, файл сохраняется на место;
  * PDF можно передать при запуске: SBStudio файл.pdf («Открыть с помощью…»);
  * журнал ошибок и автосохранение черновиков: после сбоя документ можно восстановить;
  * SBStudio --selftest — самопроверка установленной программы (без показа окна).
"""
import json
import logging
import logging.handlers
import os
import secrets
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path

APP = "S.B.STUDIO"
SELFTEST = "--selftest" in sys.argv


def data_dir():
    """Папка пользователя: журнал, черновики, настройки окна."""
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    d = base / "SBStudio"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:  # домашняя папка недоступна для записи — работаем во временной
        import tempfile
        d = Path(tempfile.gettempdir()) / f"SBStudio-{os.getpid()}"
        d.mkdir(parents=True, exist_ok=True)
    return d


DATA = data_dir()
LOG_FILE = DATA / "logs" / "sb-studio.log"


def setup_logging():
    LOG_FILE.parent.mkdir(exist_ok=True)
    h = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)  # без строки на каждый запрос

    def hook(et, ev, tb):
        logging.critical("Необработанная ошибка:\n%s", "".join(traceback.format_exception(et, ev, tb)))
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


setup_logging()
if SELFTEST and (sys.stdout is None or not hasattr(sys.stdout, "write")):
    # оконная сборка (Windows/macOS) без консоли: выводим в консоль, из которой запустили, или в файл
    out = None
    if sys.platform.startswith("win"):
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
            out = open("CONOUT$", "w", encoding="utf-8", errors="replace")
    sys.stdout = sys.stderr = out or open(DATA / "selftest.txt", "w", encoding="utf-8")
# консоль Windows по умолчанию не в UTF-8 — русский текст не должен ронять программу
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if SELFTEST and sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# --- черновики (восстановление после сбоя) ---
REC_ROOT = DATA / "recovery"
REC_DIR = REC_ROOT / f"{os.getpid()}-{int(time.time())}"
os.environ["PDFSTUDIO_RECOVERY"] = str(REC_DIR)
os.environ["PDFSTUDIO_TOKEN"] = secrets.token_urlsafe(32)
if SELFTEST:
    os.environ["SBSTUDIO_SELFTEST"] = "1"

import webview  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

import server  # noqa: E402

window = None
DIRTY = {"v": False}  # есть ли несохранённые изменения (сообщает страница)


def pid_alive(pid):
    if pid == os.getpid():
        return True
    if sys.platform.startswith("win"):
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def find_recovery():
    """Черновики от запусков, которые завершились аварийно (процесса уже нет)."""
    found = []
    if not REC_ROOT.exists():
        return found
    for d in REC_ROOT.iterdir():
        if not d.is_dir() or d == REC_DIR:
            continue
        try:
            pid = int(d.name.split("-")[0])
        except ValueError:
            continue
        if pid_alive(pid) and time.time() - d.stat().st_mtime < 7 * 86400:
            continue  # эта копия программы ещё работает
        for meta in d.glob("*.json"):
            pdf = meta.with_suffix(".pdf")
            if not pdf.exists():
                continue
            try:
                m = json.loads(meta.read_text(encoding="utf-8"))
            except Exception:
                continue
            found.append({"key": f"{d.name}/{pdf.stem}", "name": m.get("name") or pdf.name,
                          "path": m.get("path"), "time": m.get("time", 0), "file": pdf})
        if not any(d.glob("*.pdf")):
            shutil.rmtree(d, ignore_errors=True)
    found.sort(key=lambda r: -r["time"])
    return found


OPEN_TYPES = "PDF и Office (*.pdf;" + ";".join("*" + e for e in sorted(server.OFFICE_EXT)) + ")"


class Api:
    """Мост для страницы: window.pywebview.api.*"""

    def close_app(self):
        """Пользователь подтвердил закрытие без сохранения."""
        threading.Thread(target=_close_now, daemon=True).start()

    def open_dialog(self):
        r = window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                                      file_types=(OPEN_TYPES, "PDF (*.pdf)",
                                                  "Word (*.docx;*.doc;*.docm;*.dotx;*.dot;*.rtf;*.odt;*.txt)",
                                                  "Excel (*.xlsx;*.xls;*.xlsm;*.xltx;*.ods;*.csv)",
                                                  "PowerPoint (*.pptx;*.ppt;*.pptm;*.ppsx;*.pps;*.odp)", "Все файлы (*.*)"))
        return list(r) if r else None  # несколько файлов — каждый в своей вкладке

    def save_dialog(self, name, file_type):
        r = window.create_file_dialog(webview.FileDialog.SAVE, save_filename=name,
                                      file_types=(file_type, "Все файлы (*.*)"))
        if not r:
            return None
        return r if isinstance(r, str) else r[0]

    def set_dirty(self, v):
        DIRTY["v"] = bool(v)

    def set_title(self, title):
        window.title = title
        try:
            window.set_title(title)
        except Exception:
            pass

    def open_log_folder(self):
        """«Справка → Папка журнала» — для отправки журнала в поддержку."""
        p = str(LOG_FILE.parent)
        if sys.platform.startswith("win"):
            os.startfile(p)  # noqa
        else:
            import subprocess
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", p])
        return p


def preopen(argv):
    """PDF из командной строки открываем сразу, без диалогов."""
    for a in argv:
        p = Path(a)
        if p.suffix.lower() in (".pdf", *server.OFFICE_EXT) and p.is_file():
            try:
                with server.app.test_request_context():
                    r = (server.open_bytes(p.read_bytes(), p.name, None, str(p.resolve())) if p.suffix.lower() == ".pdf"
                         else server.open_office(p.read_bytes(), p.name))
                data = r.get_json() if hasattr(r, "get_json") else r[0].get_json()
                return data.get("id")
            except Exception:
                logging.exception("Не удалось открыть %s при запуске", p)
    return None


def on_closing():
    """Не закрывать молча, если есть несохранённые изменения.
    Вопрос задаём окном внутри программы и не ждём ответа здесь: системный диалог, вызванный
    из обработчика закрытия, на macOS ждёт сам себя — окно зависало."""
    if not DIRTY["v"]:
        return True
    ASKED_CLOSE.append(time.time())
    threading.Thread(target=_ask_close, daemon=True).start()
    return False


ASKED_CLOSE = []


def _ask_close():
    try:
        window.evaluate_js("askCloseApp()")
    except Exception:
        logging.exception("вопрос о закрытии")


def _close_now():
    DIRTY["v"] = False  # пользователь сам отказался от изменений — черновик не нужен
    try:
        window.destroy()
    except Exception:
        logging.exception("закрытие окна")


def fatal(msg):
    """Окно не поднялось: пишем в журнал и показываем сообщение средствами ОС."""
    logging.critical(msg)
    text = f"{APP} не удалось запустить.\n\n{msg}\n\nЖурнал: {LOG_FILE}"
    print(text, file=sys.stderr)
    if SELFTEST:  # самопроверка никогда не показывает окон — только вывод в консоль
        return
    try:
        if sys.platform.startswith("win"):
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, APP, 0x10)
        elif sys.platform == "darwin":
            import subprocess
            subprocess.run(["osascript", "-e", f'display alert "{APP}" message {json.dumps(text)}'], timeout=120)
        else:
            import subprocess
            for cmd in (["zenity", "--error", "--no-wrap", "--text", text], ["kdialog", "--error", text],
                        ["notify-send", APP, text]):
                if shutil.which(cmd[0]):
                    subprocess.run(cmd, timeout=600)
                    break
    except Exception:
        pass


def main(on_start=None):
    global window
    logging.info("Запуск %s %s, %s, Python %s", APP, server.VERSION, sys.platform, sys.version.split()[0])
    if not server.tesseract_ok():
        logging.warning("Tesseract не найден — распознавание сканов недоступно")
    server.RECOVERED[:] = [] if SELFTEST else find_recovery()
    srv = make_server("127.0.0.1", 0, server.app, threaded=False)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/?t={os.environ['PDFSTUDIO_TOKEN']}"
    doc_id = preopen([a for a in sys.argv[1:] if not a.startswith("--")])
    if doc_id:
        url += f"&doc={doc_id}"
    window = webview.create_window(APP, url, js_api=Api(), width=1440, height=920, min_size=(960, 640),
                                   background_color="#1e1e1e", text_select=True, hidden=SELFTEST)
    window.events.closing += on_closing
    gui = "qt" if sys.platform.startswith("linux") else None
    # Windows берёт значок из самого .exe и принимает только .ico; macOS — из .app
    icon = Path(server.BASE) / "assets" / ("icon.ico" if sys.platform.startswith("win") else "icon.png")
    try:
        webview.start(on_start, gui=gui, private_mode=False, storage_path=str(DATA / "webview"),
                      icon=str(icon) if icon.exists() else None)
    except Exception as e:
        fatal(f"Не удалось создать окно программы: {e}\n"
              + ("Установите Microsoft Edge WebView2 Runtime." if sys.platform.startswith("win") else ""))
        return 2
    finally:
        # не ждать дольше 2 секунд: если идёт распознавание или экспорт, сервер остановится вместе с программой
        t = threading.Thread(target=srv.shutdown, daemon=True)
        t.start()
        t.join(2)
        if not DIRTY["v"] or SELFTEST:
            shutil.rmtree(REC_DIR, ignore_errors=True)  # нормальное закрытие — черновики не нужны
    logging.info("Выход")
    return 0


def entry():
    """Точка входа собранной программы (packaging/launcher.py) и запуска из исходников."""
    if SELFTEST:
        import selftest
        return selftest.run_all()
    try:
        code = main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0
    except Exception:
        fatal(traceback.format_exc(limit=5))
        code = 1
    # окно закрыто — завершаем процесс сразу, не дожидаясь фоновых задач (иначе программа «висит» в Dock / диспетчере)
    logging.shutdown()
    try:
        sys.stdout.flush(); sys.stderr.flush()
    except Exception:
        pass
    os._exit(code or 0)


if __name__ == "__main__":
    sys.modules.setdefault("desktop", sys.modules["__main__"])
    sys.exit(entry())

