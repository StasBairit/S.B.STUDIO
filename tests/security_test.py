"""Проверка защиты: python tests/security_test.py

1. Сервер (без окна): токен, DNS rebinding (чужой Host), CSRF (чужой Origin), заголовки безопасности.
2. Окно в рабочем режиме — с той же политикой CSP, что у пользователя (не как в самопроверке):
   - мост окна к программе работает (на нём держатся «Открыть» и «Сохранить»);
   - вставленные в страницу <script> и onerror= не выполняются.
На Linux без экрана запускать с QT_QPA_PLATFORM=offscreen. Код выхода 0 — всё в порядке.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.pop("SBSTUDIO_SELFTEST", None)  # рабочий режим: строгая политика окна

import desktop  # noqa: E402  (задаёт токен окна, как при обычном запуске)
import server  # noqa: E402

results = []


def check(name, ok, extra=""):
    results.append((name, bool(ok)))
    print(("OK   " if ok else "FAIL ") + name + (f"  [{extra}]" if extra not in ("", None) else ""), flush=True)


def server_checks():
    tok = server.TOKEN
    check("токен окна задан и длинный", tok and len(tok) >= 32)
    c = server.app.test_client()
    check("без токена — отказ", c.get("/api/env").status_code == 403)
    check("неверный токен в ссылке — отказ", c.get("/?t=wrong").status_code == 403)
    c.set_cookie("pst", "wrong")
    check("неверный токен в cookie — отказ", c.get("/api/env").status_code == 403)
    c = server.app.test_client()
    r = c.get(f"/?t={tok}")
    check("верный токен — вход", r.status_code == 200)
    ck = r.headers.get("Set-Cookie", "")
    check("cookie токена: HttpOnly и SameSite=Strict", "HttpOnly" in ck and "SameSite=Strict" in ck)
    check("после входа работает cookie", c.get("/api/env").status_code == 200)
    # даже с верным токеном: проверяется именно Host, а не отсутствие cookie на чужом домене
    for host in ("evil.com", "evil.com:8765", "127.0.0.1.evil.com", "localhost.evil.com:80"):
        cc = server.app.test_client()
        check(f"DNS rebinding: Host {host} — отказ", cc.get(f"/?t={tok}", headers={"Host": host}).status_code == 403)
    for host in ("127.0.0.1:8765", "localhost:8765", "[::1]:8765"):
        cc = server.app.test_client()
        check(f"свой Host {host} — пускает", cc.get(f"/?t={tok}", headers={"Host": host}).status_code == 200)
    for origin in ("https://evil.com", "null", "http://127.0.0.1.evil.com"):
        r = c.post("/api/write-file?path=" + str(ROOT / "pwned.txt"), data=b"x", headers={"Origin": origin})
        check(f"CSRF: Origin {origin} — отказ", r.status_code == 403)
    check("CSRF: файл не записан", not (ROOT / "pwned.txt").exists())
    check("свой Origin — пускает", c.get("/api/env", headers={"Origin": "http://localhost"}).status_code == 200)
    h = c.get(f"/?t={tok}").headers
    csp = h.get("Content-Security-Policy", "")
    check("CSP: только свои скрипты, без inline", "script-src 'self'" in csp and "'unsafe-inline'" not in
          csp.split("script-src", 1)[1].split(";", 1)[0])
    check("CSP: ничего не уходит наружу", "connect-src 'self'" in csp and "default-src 'self'" in csp)
    check("CSP: нельзя встроить в чужую страницу", "frame-ancestors 'none'" in csp and h.get("X-Frame-Options") == "DENY")
    check("nosniff", h.get("X-Content-Type-Options") == "nosniff")
    check("страница с токеном не кешируется", "no-store" in h.get("Cache-Control", ""))


CALLS = []


def window_checks():
    # вызовы из окна в программу записываем вместо настоящих диалогов
    desktop.Api.save_dialog = lambda self, name, t=None: (CALLS.append(name), None)[1]
    w = desktop.window
    bridge = "window.pywebview && window.pywebview.api && window.pywebview.api.save_dialog && " \
             "window.pywebview.api.save_dialog('BRIDGE', 'pdf')"
    t0 = time.time()
    while "BRIDGE" not in CALLS and time.time() - t0 < 45:
        try:
            w.run_js(bridge)
        except Exception:  # noqa: BLE001  окно ещё не готово
            pass
        time.sleep(0.5)
    check("мост окна работает при рабочей CSP (Открыть/Сохранить)", "BRIDGE" in CALLS,
          f"{time.time() - t0:.1f} с" if "BRIDGE" in CALLS else "нет ответа за 45 с")
    # так выглядит XSS: разметка из документа попала на страницу и пытается вызвать программу
    def call(tag):
        return f"window.pywebview.api.save_dialog('{tag}', 'pdf')"
    w.run_js(f"document.body.insertAdjacentHTML('beforeend', {json.dumps('<img id=xss1 src=x onerror=' + json.dumps(call('XSS-onerror')) + '>')});"
             f"var s = document.createElement('script'); s.id = 'xss2'; s.textContent = {json.dumps(call('XSS-script'))};"
             f"document.body.appendChild(s);"
             f"var a = document.createElement('a'); a.id = 'xss3'; a.href = {json.dumps('javascript:' + call('XSS-href'))};"
             f"document.body.appendChild(a); a.click();")
    time.sleep(3)
    # контроль: вставка действительно попала на страницу, иначе проверка ничего не значит
    w.run_js("window.pywebview.api.save_dialog('MARK:' + ['xss1','xss2','xss3'].filter(function(i){"
             "return document.getElementById(i)}).length, 'pdf')")
    time.sleep(2)
    check("контроль: вставка попала на страницу", "MARK:3" in CALLS, [x for x in CALLS if x.startswith("MARK")])
    xss = [x for x in CALLS if x.startswith("XSS")]
    check("вставленные <script>, onerror= и javascript: не выполнились", not xss, xss)
    w.destroy()


if __name__ == "__main__":
    server_checks()
    try:
        desktop.main(on_start=window_checks)
    except SystemExit:
        pass
    if not any(n.startswith("мост окна") for n, _ in results):
        check("окно запустилось", False)
    fails = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(fails)}/{len(results)} OK" + (f"; ОШИБКИ: {fails}" if fails else ""), flush=True)
    os._exit(1 if fails else 0)
