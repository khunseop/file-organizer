"""파일 정리 GUI (tkinter, 표준 라이브러리만 사용).

- 규칙은 rules.json에 자동 저장 (실행 파일/스크립트와 같은 폴더)
- 규칙은 위에서부터 우선 적용, '미분류'는 항상 마지막에 고정
- 미리보기 → 실행, 실행 결과는 화면과 logs/ 폴더에 기록
- 옵션: 폴더도 이동, 오늘 수정한 파일 제외
"""

import json
import os
import shutil
import sys
import tkinter as tk
from datetime import date, datetime
from tkinter import filedialog, messagebox, simpledialog, ttk

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

RULES_PATH = os.path.join(BASE_DIR, "rules.json")
LOG_DIR = os.path.join(BASE_DIR, "logs")
UNSORTED = "미분류"

DEFAULT_CONFIG = {
    "source": "",
    "target": "",
    "move_folders": False,
    "skip_today": True,
    "rules": [
        {"folder": "문서", "keywords": [], "extensions": [".pdf", ".docx", ".hwp", ".txt", ".xlsx", ".pptx"]},
        {"folder": "이미지", "keywords": [], "extensions": [".jpg", ".jpeg", ".png", ".gif", ".webp"]},
        {"folder": "압축", "keywords": [], "extensions": [".zip", ".7z", ".rar"]},
        {"folder": "설치파일", "keywords": [], "extensions": [".exe", ".msi", ".dmg", ".pkg"]},
    ],
}


def split_list(text):
    return [t.strip() for t in text.replace(";", ",").split(",") if t.strip()]


def norm_ext(ext):
    ext = ext.lower()
    return ext if ext.startswith(".") else "." + ext


def load_config():
    if not os.path.exists(RULES_PATH):
        return json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        with open(RULES_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return json.loads(json.dumps(DEFAULT_CONFIG))
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg.update(data)
    # 미분류는 규칙 목록에 저장하지 않는다 (항상 마지막에 고정)
    cfg["rules"] = [r for r in cfg.get("rules", []) if r.get("folder") != UNSORTED]
    return cfg


def save_config(cfg):
    with open(RULES_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def match_folder(name, is_dir, rules):
    """이름에 맞는 첫 규칙의 폴더명을 돌려준다. 없으면 미분류."""
    lower = name.lower()
    ext = "" if is_dir else os.path.splitext(lower)[1]
    for rule in rules:
        keywords = [k.lower() for k in rule.get("keywords", [])]
        exts = [norm_ext(e) for e in rule.get("extensions", [])]
        if keywords and any(k in lower for k in keywords):
            return rule["folder"]
        if exts and ext in exts:
            return rule["folder"]
    return UNSORTED


def unique_path(path):
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    i = 1
    while os.path.exists(f"{root} ({i}){ext}"):
        i += 1
    return f"{root} ({i}){ext}"


def build_plan(cfg):
    """(원본 경로, 대상 폴더 경로, 표시용 폴더명) 목록."""
    source = cfg["source"]
    target = cfg["target"] or source
    rules = cfg["rules"]
    dest_names = {r["folder"] for r in rules} | {UNSORTED}
    today = date.today()
    plan = []
    for entry in sorted(os.scandir(source), key=lambda e: e.name.lower()):
        is_dir = entry.is_dir()
        if is_dir and not cfg["move_folders"]:
            continue
        if entry.name.startswith(".") or entry.name in ("desktop.ini", "Thumbs.db"):
            continue
        # 정리 대상 폴더 자체는 옮기지 않는다
        if is_dir and os.path.abspath(target) == os.path.abspath(source) and entry.name in dest_names:
            continue
        if os.path.abspath(entry.path) == os.path.abspath(target):
            continue
        if cfg["skip_today"]:
            mdate = datetime.fromtimestamp(entry.stat().st_mtime).date()
            if mdate == today:
                continue
        folder = match_folder(entry.name, is_dir, rules)
        plan.append((entry.path, os.path.join(target, folder), folder))
    return plan


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("파일 정리")
        self.geometry("900x640")
        self.minsize(760, 520)
        self.cfg = load_config()
        self.plan = []

        self.source_var = tk.StringVar(value=self.cfg["source"])
        self.target_var = tk.StringVar(value=self.cfg["target"])
        self.move_folders_var = tk.BooleanVar(value=self.cfg["move_folders"])
        self.skip_today_var = tk.BooleanVar(value=self.cfg["skip_today"])

        self._build_ui()
        self._refresh_rules()

    # ---------- UI ----------
    def _build_ui(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        for row, (label, var, cmd) in enumerate(
            [("정리할 폴더", self.source_var, self._pick_source),
             ("옮길 위치 (비우면 같은 폴더)", self.target_var, self._pick_target)]
        ):
            ttk.Label(top, text=label).grid(row=row, column=0, sticky="w", pady=2)
            entry = ttk.Entry(top, textvariable=var)
            entry.grid(row=row, column=1, sticky="ew", padx=6)
            entry.bind("<FocusOut>", lambda e: self._save())
            ttk.Button(top, text="찾아보기", command=cmd).grid(row=row, column=2)
        top.columnconfigure(1, weight=1)

        opts = ttk.Frame(self, padding=(8, 0))
        opts.pack(fill="x")
        ttk.Checkbutton(opts, text="폴더도 이동", variable=self.move_folders_var,
                        command=self._save).pack(side="left")
        ttk.Checkbutton(opts, text="오늘 수정한 파일 제외", variable=self.skip_today_var,
                        command=self._save).pack(side="left", padx=12)

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=8)

        # 규칙
        rule_frame = ttk.LabelFrame(paned, text="규칙 (위에서부터 우선)", padding=6)
        self.rule_tree = ttk.Treeview(rule_frame, columns=("folder", "keywords", "exts"),
                                      show="headings", height=10, selectmode="browse")
        for col, text, width in (("folder", "폴더", 90), ("keywords", "키워드", 110), ("exts", "확장자", 140)):
            self.rule_tree.heading(col, text=text)
            self.rule_tree.column(col, width=width)
        self.rule_tree.pack(fill="both", expand=True)
        self.rule_tree.bind("<Double-1>", lambda e: self._edit_rule())
        btns = ttk.Frame(rule_frame)
        btns.pack(fill="x", pady=(6, 0))
        for text, cmd in (("추가", self._add_rule), ("수정", self._edit_rule), ("삭제", self._delete_rule),
                          ("▲", lambda: self._move_rule(-1)), ("▼", lambda: self._move_rule(1))):
            ttk.Button(btns, text=text, command=cmd, width=5).pack(side="left", padx=1)
        paned.add(rule_frame, weight=1)

        # 미리보기
        prev_frame = ttk.LabelFrame(paned, text="미리보기", padding=6)
        self.prev_tree = ttk.Treeview(prev_frame, columns=("name", "dest"), show="headings")
        self.prev_tree.heading("name", text="이름")
        self.prev_tree.heading("dest", text="이동할 폴더")
        self.prev_tree.column("name", width=280)
        self.prev_tree.column("dest", width=100)
        sb = ttk.Scrollbar(prev_frame, orient="vertical", command=self.prev_tree.yview)
        self.prev_tree.configure(yscrollcommand=sb.set)
        self.prev_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        paned.add(prev_frame, weight=2)

        actions = ttk.Frame(self, padding=(8, 0))
        actions.pack(fill="x")
        ttk.Button(actions, text="미리보기", command=self.preview).pack(side="left")
        ttk.Button(actions, text="실행", command=self.execute).pack(side="left", padx=6)
        ttk.Button(actions, text="로그 폴더 열기", command=self._open_logs).pack(side="right")

        log_frame = ttk.LabelFrame(self, text="로그", padding=6)
        log_frame.pack(fill="both", padx=8, pady=8)
        self.log_text = tk.Text(log_frame, height=8, state="disabled")
        self.log_text.pack(fill="both", expand=True)

    # ---------- 설정 저장 ----------
    def _save(self):
        self.cfg["source"] = self.source_var.get().strip()
        self.cfg["target"] = self.target_var.get().strip()
        self.cfg["move_folders"] = self.move_folders_var.get()
        self.cfg["skip_today"] = self.skip_today_var.get()
        try:
            save_config(self.cfg)
        except OSError as e:
            self.log(f"설정 저장 실패: {e}")

    def _pick_source(self):
        path = filedialog.askdirectory(initialdir=self.source_var.get() or None)
        if path:
            self.source_var.set(path)
            self._save()

    def _pick_target(self):
        path = filedialog.askdirectory(initialdir=self.target_var.get() or self.source_var.get() or None)
        if path:
            self.target_var.set(path)
            self._save()

    # ---------- 규칙 ----------
    def _refresh_rules(self, select=None):
        self.rule_tree.delete(*self.rule_tree.get_children())
        for i, r in enumerate(self.cfg["rules"]):
            self.rule_tree.insert("", "end", iid=str(i), values=(
                r["folder"], ", ".join(r.get("keywords", [])), ", ".join(r.get("extensions", []))))
        self.rule_tree.insert("", "end", iid="unsorted", values=(UNSORTED, "(그 외 전부)", "고정"))
        if select is not None:
            self.rule_tree.selection_set(str(select))

    def _selected_index(self):
        sel = self.rule_tree.selection()
        if not sel or sel[0] == "unsorted":
            return None
        return int(sel[0])

    def _rule_dialog(self, rule=None):
        rule = rule or {"folder": "", "keywords": [], "extensions": []}
        folder = simpledialog.askstring("규칙", "폴더 이름:", initialvalue=rule["folder"], parent=self)
        if not folder or not folder.strip():
            return None
        folder = folder.strip()
        if folder == UNSORTED:
            messagebox.showwarning("규칙", f"'{UNSORTED}'는 고정 규칙이라 쓸 수 없습니다.")
            return None
        kw = simpledialog.askstring("규칙", "파일명 키워드 (쉼표로 구분, 비워도 됨):",
                                    initialvalue=", ".join(rule["keywords"]), parent=self)
        if kw is None:
            return None
        ex = simpledialog.askstring("규칙", "확장자 (쉼표로 구분, 예: pdf, .txt):",
                                    initialvalue=", ".join(rule["extensions"]), parent=self)
        if ex is None:
            return None
        keywords = split_list(kw)
        extensions = [norm_ext(e) for e in split_list(ex)]
        if not keywords and not extensions:
            messagebox.showwarning("규칙", "키워드나 확장자 중 하나는 입력해야 합니다.")
            return None
        return {"folder": folder, "keywords": keywords, "extensions": extensions}

    def _add_rule(self):
        rule = self._rule_dialog()
        if rule:
            self.cfg["rules"].append(rule)
            self._save()
            self._refresh_rules(len(self.cfg["rules"]) - 1)

    def _edit_rule(self):
        i = self._selected_index()
        if i is None:
            return
        rule = self._rule_dialog(self.cfg["rules"][i])
        if rule:
            self.cfg["rules"][i] = rule
            self._save()
            self._refresh_rules(i)

    def _delete_rule(self):
        i = self._selected_index()
        if i is None:
            return
        if messagebox.askyesno("규칙 삭제", f"'{self.cfg['rules'][i]['folder']}' 규칙을 삭제할까요?"):
            del self.cfg["rules"][i]
            self._save()
            self._refresh_rules()

    def _move_rule(self, delta):
        i = self._selected_index()
        if i is None:
            return
        j = i + delta
        rules = self.cfg["rules"]
        if 0 <= j < len(rules):
            rules[i], rules[j] = rules[j], rules[i]
            self._save()
            self._refresh_rules(j)

    # ---------- 미리보기 / 실행 ----------
    def log(self, msg):
        line = f"[{datetime.now():%H:%M:%S}] {msg}"
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            with open(os.path.join(LOG_DIR, f"{date.today():%Y-%m-%d}.log"), "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d} {line}\n")
        except OSError:
            pass

    def preview(self):
        self._save()
        source = self.cfg["source"]
        if not source or not os.path.isdir(source):
            messagebox.showwarning("미리보기", "정리할 폴더를 먼저 선택하세요.")
            return False
        try:
            self.plan = build_plan(self.cfg)
        except OSError as e:
            messagebox.showerror("미리보기", f"폴더를 읽을 수 없습니다: {e}")
            return False
        self.prev_tree.delete(*self.prev_tree.get_children())
        for src, _, folder in self.plan:
            name = os.path.basename(src) + ("/" if os.path.isdir(src) else "")
            self.prev_tree.insert("", "end", values=(name, folder))
        self.log(f"미리보기: {len(self.plan)}개 항목")
        return True

    def execute(self):
        if not self.preview():
            return
        if not self.plan:
            messagebox.showinfo("실행", "옮길 항목이 없습니다.")
            return
        if not messagebox.askyesno("실행", f"{len(self.plan)}개 항목을 이동할까요?"):
            return
        moved = failed = 0
        for src, dest_dir, _ in self.plan:
            try:
                os.makedirs(dest_dir, exist_ok=True)
                dest = unique_path(os.path.join(dest_dir, os.path.basename(src)))
                shutil.move(src, dest)
                moved += 1
                self.log(f"이동: {src} -> {dest}")
            except (OSError, shutil.Error) as e:
                failed += 1
                self.log(f"실패: {src} ({e})")
        self.log(f"완료: 이동 {moved}개, 실패 {failed}개")
        self.preview()
        messagebox.showinfo("실행", f"이동 {moved}개, 실패 {failed}개")

    def _open_logs(self):
        os.makedirs(LOG_DIR, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(LOG_DIR)
        elif sys.platform == "darwin":
            os.system(f'open "{LOG_DIR}"')
        else:
            os.system(f'xdg-open "{LOG_DIR}"')


if __name__ == "__main__":
    App().mainloop()
