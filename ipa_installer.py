"""
IPA Installer v2
Два режима:
  1) Обычная установка (installation_proxy) — как через iTunes.
  2) Системная установка (джейлбрейк, rootless) — приложение кладётся в
     /var/jb/Applications, регистрируется через uicache и живёт как
     «вшитое» в систему: не истекает через 7 дней, не нужен Apple ID,
     переживает перезагрузки.

Требования:
  Python 3.9+, pip install pymobiledevice3 paramiko
  Windows: iTunes или «Apple Devices» (USB-драйвер)
  Для системного режима на iPhone: OpenSSH (пароль root: alpine) и ldid
"""
import importlib.util
import json
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
import zipfile
from tkinter import filedialog, messagebox, ttk

FROZEN = getattr(sys, "frozen", False)
# В собранном .exe pymobiledevice3 вызывается этим же exe с флагом --pmd
PMD = [sys.executable, "--pmd"] if FROZEN else [sys.executable, "-m", "pymobiledevice3"]
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
JB_APPS = "/var/jb/Applications"
LOCAL_PORT = 2222

LINKS = {
    "python": "https://www.python.org/downloads/",
    "apple": "https://apps.microsoft.com/detail/9np83lwlpz9k",
    "itunes": "https://www.apple.com/itunes/",
    "sileo": "https://getsileo.app/",
    "ldid": "https://github.com/ProcursusTeam/ldid",
}


def run(args, timeout=600):
    p = subprocess.run(PMD + args, capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()


class SSH:
    """SSH к iPhone через USB (usbmux forward), без Wi-Fi."""

    def __init__(self, password="alpine"):
        import paramiko
        self.fwd = subprocess.Popen(
            PMD + ["usbmux", "forward", str(LOCAL_PORT), "22"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=NOWIN)
        time.sleep(2.5)
        self.c = paramiko.SSHClient()
        self.c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.c.connect("127.0.0.1", port=LOCAL_PORT, username="root",
                       password=password, timeout=15,
                       allow_agent=False, look_for_keys=False)
        self.sftp = self.c.open_sftp()

    def cmd(self, command):
        _, o, e = self.c.exec_command(command)
        out = o.read().decode(errors="ignore") + e.read().decode(errors="ignore")
        return o.channel.recv_exit_status(), out.strip()

    def put_dir(self, local, remote):
        self.cmd(f"mkdir -p '{remote}'")
        for name in os.listdir(local):
            lp = os.path.join(local, name)
            rp = f"{remote}/{name}"
            if os.path.isdir(lp):
                self.put_dir(lp, rp)
            else:
                self.sftp.put(lp, rp)

    def close(self):
        try:
            self.sftp.close()
            self.c.close()
        finally:
            self.fwd.terminate()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("IPA Installer")
        self.geometry("640x640")
        self.items = []  # (kind, id)

        self.status = tk.StringVar(value="Устройство не найдено")
        ttk.Label(self, textvariable=self.status,
                  font=("Segoe UI", 11, "bold")).pack(pady=8)

        row = ttk.Frame(self); row.pack(pady=4)
        ttk.Button(row, text="🔄 Найти iPhone", command=self.find).grid(row=0, column=0, padx=4)
        ttk.Button(row, text="🤝 Доверять", command=self.pair).grid(row=0, column=1, padx=4)
        ttk.Button(row, text="📦 Импорт IPA", command=self.import_ipa).grid(row=0, column=2, padx=4)

        self.system_mode = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self, variable=self.system_mode,
            text="⚙️ Вшить в систему (джейлбрейк, /var/jb/Applications)"
        ).pack(pady=4)

        ttk.Label(self, text="Приложения ([JB] — вшитые в систему):").pack(anchor="w", padx=10)
        self.lb = tk.Listbox(self, height=12)
        self.lb.pack(fill="both", expand=True, padx=10, pady=4)

        row2 = ttk.Frame(self); row2.pack(pady=4)
        ttk.Button(row2, text="📋 Обновить", command=self.list_apps).grid(row=0, column=0, padx=4)
        ttk.Button(row2, text="🗑 Удалить выбранное", command=self.uninstall).grid(row=0, column=1, padx=4)

        self.log = tk.Text(self, height=9, state="disabled")
        self.log.pack(fill="x", padx=10, pady=8)
        self.after(200, self.check_env)
        self.after(1500, self.find)

    def say(self, text):
        def w():
            self.log.config(state="normal")
            self.log.insert("end", text + "\n")
            self.log.see("end")
            self.log.config(state="disabled")
        self.after(0, w)

    def bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()


    # ---------- проверка окружения ----------
    def need(self, title, text, url):
        """Показать, чего не хватает, и предложить открыть ссылку."""
        def w():
            if messagebox.askyesno(title, f"{text}\n\nОткрыть страницу скачивания?\n{url}"):
                webbrowser.open(url)
        self.after(0, w)

    def check_env(self):
        def job():
            for mod in (() if FROZEN else ("pymobiledevice3", "paramiko")):
                if importlib.util.find_spec(mod) is None:
                    self.say(f"Ставлю недостающий модуль {mod}...")
                    p = subprocess.run([sys.executable, "-m", "pip", "install", mod],
                                       capture_output=True, text=True, creationflags=NOWIN)
                    if p.returncode != 0:
                        self.need("Не хватает модуля",
                                  f"Не удалось установить {mod}. Проверь интернет и Python.",
                                  LINKS["python"])
            if os.name == "nt":
                p = subprocess.run(["sc", "query", "Apple Mobile Device Service"],
                                   capture_output=True, text=True, creationflags=NOWIN)
                if p.returncode != 0:
                    self.need("Не хватает драйвера Apple",
                              "Не найден Apple Mobile Device Service. Без него ПК не видит iPhone.\n"
                              "Установи «Apple Devices» (Microsoft Store) или iTunes.",
                              LINKS["apple"])
        self.bg(job)

    def explain_ssh_error(self, e):
        t = str(e).lower()
        if "refused" in t or "10061" in t or "timed out" in t or "banner" in t:
            self.need("Нет OpenSSH на iPhone",
                      "iPhone не отвечает по SSH. Установи пакет «openssh» через Sileo/Zebra "
                      "(нужен джейлбрейк).", LINKS["sileo"])
        elif "authentication" in t:
            self.say("❌ Неверный пароль root (по умолчанию alpine).")
        else:
            self.say(f"❌ Ошибка: {e}")

    # ---------- устройство ----------
    def find(self):
        def job():
            try:
                code, out = run(["usbmux", "list"], 30)
                devs = json.loads(out) if code == 0 else []
            except Exception as e:
                devs = []
                self.say(f"Ошибка: {e}")
            if devs:
                d = devs[0]
                name = d.get("DeviceName") or d.get("ProductType") or "iPhone"
                self.status.set(f"✅ {name} {d.get('ProductVersion', '')}")
                self.list_apps()
            else:
                self.status.set("Устройство не найдено — подключи и разблокируй iPhone")
        self.bg(job)

    def pair(self):
        def job():
            self.say("Нажми «Доверять» на iPhone и введи код-пароль...")
            code, out = run(["lockdown", "pair"], 120)
            self.say(out or ("Готово" if code == 0 else "Не удалось"))
            self.find()
        self.bg(job)

    # ---------- установка ----------
    def import_ipa(self):
        path = filedialog.askopenfilename(title="Выбери IPA", filetypes=[("IPA", "*.ipa")])
        if not path:
            return
        system = self.system_mode.get()
        self.bg(lambda: self.install_system(path) if system else self.install_normal(path))

    def install_normal(self, path):
        self.say(f"Установка: {os.path.basename(path)}")
        code, out = run(["apps", "install", path], 900)
        self.say(out[-1200:])
        self.say("✅ Установлено" if code == 0 else "❌ Ошибка установки")
        self.list_apps()

    def install_system(self, path):
        tmp = tempfile.mkdtemp()
        ssh = None
        try:
            self.say("Распаковка IPA...")
            with zipfile.ZipFile(path) as z:
                z.extractall(tmp)
            payload = os.path.join(tmp, "Payload")
            app = next(n for n in os.listdir(payload) if n.endswith(".app"))
            app_dir = os.path.join(payload, app)
            with open(os.path.join(app_dir, "Info.plist"), "rb") as f:
                exe = plistlib.load(f).get("CFBundleExecutable")

            self.say("Подключение по SSH через USB...")
            ssh = SSH()
            remote = f"{JB_APPS}/{app}"
            ssh.cmd(f"rm -rf '{remote}'")
            self.say("Копирование файлов...")
            ssh.put_dir(app_dir, remote)

            self.say("Права и подпись...")
            ssh.cmd(f"chown -R root:wheel '{remote}'; chmod -R 755 '{remote}'")
            if exe:
                c, _ = ssh.cmd("which ldid || ls /var/jb/usr/bin/ldid")
                if c != 0:
                    self.need("Нет ldid на iPhone",
                              "Пакет «ldid» не установлен. Поставь его через Sileo/Zebra "
                              "(репозиторий Procursus).", LINKS["ldid"])
                else:
                    ssh.cmd(f"ldid -S '{remote}/{exe}'")
            c, o = ssh.cmd(f"uicache -p '{remote}'")
            self.say(o or "uicache выполнен")
            self.say("✅ Приложение вшито в систему, иконка на домашнем экране")
        except StopIteration:
            self.say("❌ В IPA нет .app в Payload")
        except Exception as e:
            self.explain_ssh_error(e)
        finally:
            if ssh:
                ssh.close()
            shutil.rmtree(tmp, ignore_errors=True)
        self.list_apps()

    # ---------- список / удаление ----------
    def list_apps(self):
        def job():
            self.items = []
            names = []
            code, out = run(["apps", "list"], 60)
            if code == 0:
                try:
                    for bid, info in json.loads(out).items():
                        n = info.get("CFBundleDisplayName") or info.get("CFBundleName") or bid
                        self.items.append(("user", bid))
                        names.append(f"{n}  ({bid})")
                except Exception:
                    self.say("Не удалось прочитать список приложений")
            try:
                ssh = SSH()
                _, o = ssh.cmd(f"ls -1 {JB_APPS}")
                ssh.close()
                for n in o.splitlines():
                    if n.endswith(".app"):
                        self.items.append(("jb", n))
                        names.append(f"[JB] {n}")
            except Exception:
                pass  # нет SSH/джейлбрейка — просто не показываем [JB]

            def fill():
                self.lb.delete(0, "end")
                for n in names:
                    self.lb.insert("end", n)
            self.after(0, fill)
        self.bg(job)

    def uninstall(self):
        sel = self.lb.curselection()
        if not sel:
            return
        kind, ident = self.items[sel[0]]
        if not messagebox.askyesno("Удалить", f"Удалить {ident} с iPhone?"):
            return

        def job():
            if kind == "user":
                code, out = run(["apps", "uninstall", ident], 120)
                self.say(out or ("🗑 Удалено" if code == 0 else "Ошибка"))
            else:
                try:
                    ssh = SSH()
                    ssh.cmd(f"uicache -u '{JB_APPS}/{ident}'")
                    ssh.cmd(f"rm -rf '{JB_APPS}/{ident}'")
                    ssh.cmd("uicache -a")
                    ssh.close()
                    self.say("🗑 Вшитое приложение удалено")
                except Exception as e:
                    self.say(f"Ошибка: {e}")
            self.list_apps()
        self.bg(job)


def pmd_main():
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    from pymobiledevice3.__main__ import main
    sys.argv = ["pymobiledevice3"] + sys.argv[2:]
    main()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--pmd":
        pmd_main()
    else:
        try:
            App().mainloop()
        except Exception:
            import traceback
            log = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "crash.log")
            with open(log, "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0, "Ошибка запуска. Подробности в crash.log рядом с программой.",
                    "IPA Installer", 0x10)
            except Exception:
                pass
            raise
