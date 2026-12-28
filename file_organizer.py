import json, os, sys, shutil, threading, datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
RULES_FILE = os.path.join(BASE, "rules.json")
LOGDIR = os.path.join(BASE, "logs")
FALLBACK = "미분류"

DEFAULT = {
    "src": "C:/Users/me/Downloads",
    "dst": "D:/작업",
    "skip_today": False,
    "dirs": True,
    "rules": [
        {"name": "정책삭제", "keywords": "정책삭제|삭제요청|정책 삭제", "exts": "", "date": "Y"},
        {"name": "이슈", "keywords": "이슈|장애|issue|incident", "exts": "", "date": "Y"},
        {"name": "유지보수", "keywords": "유지보수|정기점검|caseopen|case open|case_open|release note|releasenote|release_note|릴리즈노트|패치", "exts": "", "date": "M"},
        {"name": "월보", "keywords": "월보|월간보고", "exts": "", "date": "N"},
        {"name": "주간보고", "keywords": "주간보고|주보|weekly", "exts": "", "date": "N"},
        {"name": "가이드", "keywords": "가이드|guide|매뉴얼|manual|절차서", "exts": "", "date": "N"},
        {"name": "현황", "keywords": "현황|목록|inventory", "exts": "", "date": "N"},
        {"name": "방화벽", "keywords": "방화벽|FW|palo|NGF", "exts": "", "date": "N"},
        {"name": "프록시", "keywords": "프록시|proxy|SWG|skyhigh|menlo", "exts": "", "date": "N"},
        {"name": "관제장비", "keywords": "관제|TAP|IDS|sandbox|샌드박스", "exts": "", "date": "N"},
        {"name": FALLBACK, "keywords": "", "exts": "", "date": "Y"},
    ],
}


def split(s):
    return [x.strip().lstrip(".").lower() for x in (s or "").split("|") if x.strip()]


def load_settings():
    if os.path.exists(RULES_FILE):
        try:
            with open(RULES_FILE, encoding="utf-8") as f:
                data = json.load(f)
            return {**DEFAULT, **data}
        except Exception as e:
            messagebox.showerror("오류", f"rules.json을 읽지 못해 기본값으로 시작해요.\n{e}")
    return json.loads(json.dumps(DEFAULT))


def save_settings(data):
    with open(RULES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def target_folder(rule, dst, mtime):
    folder = os.path.join(dst, rule["name"])
    if rule["date"] == "Y":
        folder = os.path.join(folder, f"{mtime:%Y-%m-%d}_{rule['name']}")
    elif rule["date"] == "M":
        folder = os.path.join(folder, f"{mtime:%Y-%m}")
    return folder


def make_plan(data):
    src, dst = data["src"], data["dst"]
    today = datetime.date.today()
    rules = [(r, split(r["keywords"]), split(r["exts"])) for r in data["rules"]]
    plan = []
    for e in sorted(os.scandir(src), key=lambda x: x.name.lower()):
        is_dir = e.is_dir()
        if (is_dir and not data["dirs"]) or (not is_dir and not e.is_file()):
            continue
        if e.name.startswith("~$"):
            continue
        mtime = datetime.datetime.fromtimestamp(e.stat().st_mtime)
        if data["skip_today"] and mtime.date() == today:
            continue
        low = e.name.lower()
        ext = "" if is_dir else os.path.splitext(e.name)[1].lstrip(".").lower()
        for r, kws, exts in rules:
            if kws and not any(k in low for k in kws):
                continue
            if exts and (is_dir or ext not in exts):
                continue
            plan.append((r["name"], e.path, target_folder(r, dst, mtime)))
            break
    return plan


def unique_path(folder, name):
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(name)
    i = 1
    while os.path.exists(os.path.join(folder, f"{base} ({i}){ext}")):
        i += 1
    return os.path.join(folder, f"{base} ({i}){ext}")


def execute(plan):
    results = []
    for rule, path, folder in plan:
        try:
            os.makedirs(folder, exist_ok=True)
            dest = unique_path(folder, os.path.basename(path))
            shutil.move(path, dest)
            results.append((rule, path, dest, "완료"))
        except Exception as e:
            results.append((rule, path, folder, f"실패: {e}"))
    os.makedirs(LOGDIR, exist_ok=True)
    log = os.path.join(LOGDIR, datetime.date.today().strftime("%Y%m%d") + ".txt")
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"===== {datetime.datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
        for r in results:
            f.write("\t".join(r) + "\n")
    return results, log


class App:
    def __init__(self, root):
        self.root = root
        root.title("파일 정리")
        root.geometry("960x720")
        self.data = load_settings()
        self.normalize()
        self.src = tk.StringVar(value=self.data["src"])
        self.dst = tk.StringVar(value=self.data["dst"])
        self.skip_today = tk.BooleanVar(value=self.data["skip_today"])
        self.dirs = tk.BooleanVar(value=self.data["dirs"])
        self.f_name, self.f_kw, self.f_ext = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.f_mode = tk.StringVar(value="N")
        self.build()
        self.refresh()
        for v in (self.src, self.dst, self.skip_today, self.dirs):
            v.trace_add("write", lambda *_: self.save())

    # ---------- 화면 ----------
    def build(self):
        top = ttk.Frame(self.root, padding=8)
        top.pack(fill="x")
        for i, (label, var) in enumerate((("원본(inbox)", self.src), ("대상 기본폴더", self.dst))):
            ttk.Label(top, text=label, width=12).grid(row=i, column=0, sticky="w")
            ttk.Entry(top, textvariable=var).grid(row=i, column=1, sticky="we", padx=4, pady=2)
            ttk.Button(top, text="찾기", command=lambda v=var: self.pick(v)).grid(row=i, column=2)
        top.columnconfigure(1, weight=1)
        opt = ttk.Frame(self.root, padding=(8, 0))
        opt.pack(fill="x")
        ttk.Checkbutton(opt, text="폴더도 이동", variable=self.dirs).pack(side="left")
        ttk.Checkbutton(opt, text="오늘 수정한 파일 제외", variable=self.skip_today).pack(side="left", padx=12)

        mid = ttk.Frame(self.root, padding=8)
        mid.pack(fill="both", expand=True)
        cols = ("순위", "규칙명", "키워드", "확장자", "날짜폴더")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", height=11, selectmode="browse")
        for c, w in zip(cols, (50, 110, 440, 150, 70)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="center" if c in ("순위", "날짜폴더") else "w")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        side = ttk.Frame(mid, padding=(8, 0))
        side.pack(side="left", fill="y")
        ttk.Button(side, text="▲ 위로", command=lambda: self.move(-1)).pack(fill="x", pady=2)
        ttk.Button(side, text="▼ 아래로", command=lambda: self.move(1)).pack(fill="x", pady=2)
        ttk.Button(side, text="삭제", command=self.delete).pack(fill="x", pady=(16, 2))

        form = ttk.LabelFrame(self.root, text="규칙 편집 (키워드·확장자는 | 로 구분, 대소문자 무시)", padding=8)
        form.pack(fill="x", padx=8)
        ttk.Label(form, text="규칙명").grid(row=0, column=0)
        ttk.Entry(form, textvariable=self.f_name, width=14).grid(row=0, column=1, padx=4)
        ttk.Label(form, text="키워드").grid(row=0, column=2)
        ttk.Entry(form, textvariable=self.f_kw).grid(row=0, column=3, padx=4, sticky="we")
        ttk.Label(form, text="확장자").grid(row=0, column=4)
        ttk.Entry(form, textvariable=self.f_ext, width=14).grid(row=0, column=5, padx=4)
        ttk.Label(form, text="날짜").grid(row=0, column=6)
        ttk.Combobox(form, textvariable=self.f_mode, values=("Y", "M", "N"),
                     width=3, state="readonly").grid(row=0, column=7, padx=4)
        form.columnconfigure(3, weight=1)
        btns = ttk.Frame(form)
        btns.grid(row=1, column=0, columnspan=8, sticky="e", pady=(6, 0))
        ttk.Button(btns, text="새 규칙 추가", command=self.add).pack(side="left", padx=2)
        ttk.Button(btns, text="선택 규칙 수정", command=self.edit).pack(side="left", padx=2)

        bar = ttk.Frame(self.root, padding=8)
        bar.pack(fill="x")
        ttk.Button(bar, text="미리보기", command=self.preview).pack(side="left")
        ttk.Button(bar, text="실행", command=self.run).pack(side="left", padx=6)
        self.status = ttk.Label(bar, text="Y=일별 M=월별 N=없음 · 위에서부터 먼저 적용 · 미분류는 항상 마지막")
        self.status.pack(side="right")

        res = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        res.pack(fill="both", expand=True)
        rcols = ("규칙", "이름", "이동 위치", "결과")
        self.result = ttk.Treeview(res, columns=rcols, show="headings", height=9)
        for c, w in zip(rcols, (90, 260, 460, 110)):
            self.result.heading(c, text=c)
            self.result.column(c, width=w)
        self.result.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(res, command=self.result.yview)
        sb.pack(side="left", fill="y")
        self.result.configure(yscrollcommand=sb.set)

    def pick(self, var):
        d = filedialog.askdirectory()
        if d:
            var.set(d.replace("\\", "/"))

    # ---------- 규칙 ----------
    @property
    def rules(self):
        return self.data["rules"]

    def normalize(self):
        if not any(r["name"] == FALLBACK for r in self.rules):
            self.rules.append({"name": FALLBACK, "keywords": "", "exts": "", "date": "Y"})
        self.rules.sort(key=lambda r: r["name"] == FALLBACK)

    def save(self):
        self.data.update(src=self.src.get().strip(), dst=self.dst.get().strip(),
                         skip_today=self.skip_today.get(), dirs=self.dirs.get())
        try:
            save_settings(self.data)
        except Exception as e:
            messagebox.showerror("저장 실패", str(e))

    def refresh(self, select=None):
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.rules):
            self.tree.insert("", "end", iid=str(i),
                             values=(i + 1, r["name"], r["keywords"], r["exts"], r["date"]))
        if select is not None and 0 <= select < len(self.rules):
            self.tree.selection_set(str(select))
            self.tree.see(str(select))

    def selected(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def on_select(self, _):
        i = self.selected()
        if i is None:
            return
        r = self.rules[i]
        self.f_name.set(r["name"])
        self.f_kw.set(r["keywords"])
        self.f_ext.set(r["exts"])
        self.f_mode.set(r["date"])

    def form_rule(self):
        name = self.f_name.get().strip()
        if not name:
            messagebox.showwarning("확인", "규칙명을 입력해 주세요.")
            return None
        return {"name": name, "keywords": self.f_kw.get().strip(),
                "exts": self.f_ext.get().strip(), "date": self.f_mode.get() or "N"}

    def dup(self, name, skip=None):
        return any(j != skip and r["name"] == name for j, r in enumerate(self.rules))

    def add(self):
        r = self.form_rule()
        if not r:
            return
        if r["name"] == FALLBACK or self.dup(r["name"]):
            messagebox.showwarning("확인", "같은 이름의 규칙이 있어요.")
            return
        if not r["keywords"] and not r["exts"]:
            messagebox.showwarning("확인", "키워드나 확장자 중 하나는 입력해 주세요.")
            return
        i = len(self.rules) - 1
        self.rules.insert(i, r)
        self.save()
        self.refresh(i)

    def edit(self):
        i, r = self.selected(), self.form_rule()
        if i is None or not r:
            return
        if self.rules[i]["name"] == FALLBACK:
            r.update(name=FALLBACK, keywords="", exts="")
        elif r["name"] == FALLBACK or self.dup(r["name"], skip=i):
            messagebox.showwarning("확인", "같은 이름의 규칙이 있어요.")
            return
        self.rules[i] = r
        self.save()
        self.refresh(i)

    def delete(self):
        i = self.selected()
        if i is None:
            return
        if self.rules[i]["name"] == FALLBACK:
            messagebox.showinfo("안내", "미분류 규칙은 지울 수 없어요.")
            return
        if messagebox.askyesno("삭제", f"'{self.rules[i]['name']}' 규칙을 지울까요?"):
            del self.rules[i]
            self.save()
            self.refresh(min(i, len(self.rules) - 1))

    def move(self, d):
        i = self.selected()
        if i is None:
            return
        j = i + d
        if j < 0 or j >= len(self.rules) or FALLBACK in (self.rules[i]["name"], self.rules[j]["name"]):
            return
        self.rules[i], self.rules[j] = self.rules[j], self.rules[i]
        self.save()
        self.refresh(j)

    # ---------- 실행 ----------
    def check_paths(self):
        src, dst = self.data["src"], self.data["dst"]
        if not os.path.isdir(src):
            messagebox.showwarning("확인", "원본(inbox) 폴더가 없어요.")
            return False
        a = os.path.normcase(os.path.abspath(src)) + os.sep
        b = os.path.normcase(os.path.abspath(dst)) + os.sep
        if b.startswith(a):
            messagebox.showwarning("확인", "대상 폴더가 inbox 안에 있으면 안 돼요.")
            return False
        return True

    def show(self, rows):
        self.result.delete(*self.result.get_children())
        for row in rows:
            self.result.insert("", "end", values=row)

    def preview(self):
        self.save()
        if not self.check_paths():
            return
        plan = make_plan(self.data)
        self.show([(r, os.path.basename(p), f, "예정") for r, p, f in plan])
        self.status.config(text=f"이동 예정 {len(plan)}개")

    def run(self):
        self.save()
        if not self.check_paths():
            return
        plan = make_plan(self.data)
        if not plan:
            self.show([])
            self.status.config(text="옮길 파일이 없어요")
            return
        if not messagebox.askyesno("실행", f"{len(plan)}개를 실제로 옮길까요?"):
            return
        self.status.config(text="옮기는 중...")

        def work():
            results, log = execute(plan)
            ok = sum(1 for r in results if r[3] == "완료")
            rows = [(r, os.path.basename(p), d, s) for r, p, d, s in results]
            self.root.after(0, lambda: (self.show(rows),
                                        self.status.config(text=f"완료 {ok} / 전체 {len(results)} · 로그 {log}")))

        threading.Thread(target=work, daemon=True).start()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()