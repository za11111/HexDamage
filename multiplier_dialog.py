from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from multiplier_settings import DEFAULT_BOMB_THRESHOLD


class MultiplierSettingsDialog(tk.Toplevel):
    def __init__(self, parent, rules, current_players, on_save, bomb_threshold=DEFAULT_BOMB_THRESHOLD):
        super().__init__(parent)
        self.title("倍率与炸弹设置")
        self.geometry("740x600")
        self.minsize(665, 500)
        self.configure(bg="#101827")
        self.transient(parent)
        self.rows = []
        self.current_players = current_players
        self.on_save = on_save
        outer = ttk.Frame(self, padding=20)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(5, weight=1)
        ttk.Label(outer, text="队员基础倍率", font=("Microsoft YaHei UI", 16, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(outer, text="按完整名字匹配，建议保留 #编号；未设置的队员默认 1.00×。",
                  style="Muted.TLabel", wraplength=580).grid(row=1, column=0, sticky="w", pady=(8, 4))
        ttk.Label(outer, text="支持 1.2、1.2x 或 120%。单人组的 ×2 加成会另外计算。",
                  style="Muted.TLabel", wraplength=580).grid(row=2, column=0, sticky="w")
        actions = ttk.Frame(outer)
        actions.grid(row=3, column=0, sticky="ew", pady=(14, 10))
        ttk.Button(actions, text="+ 添加队员", command=self.add_row).pack(side=tk.LEFT)
        ttk.Button(actions, text="从当前名单添加", command=self.add_current_players).pack(side=tk.LEFT, padx=8)
        bomb = ttk.Frame(outer)
        bomb.grid(row=3, column=0, sticky="ew", pady=(6, 14))
        ttk.Label(bomb, text="炸弹伤害差", font=("Microsoft YaHei UI", 11, "bold"), foreground="#ffd178").pack(side=tk.LEFT)
        self.bomb_threshold = tk.StringVar(value=f"{bomb_threshold:,}")
        ttk.Entry(bomb, textvariable=self.bomb_threshold, width=12, justify=tk.RIGHT).pack(side=tk.LEFT, padx=10)
        ttk.Button(bomb, text="恢复 5 万", command=lambda: self.bomb_threshold.set(f"{DEFAULT_BOMB_THRESHOLD:,}")).pack(side=tk.LEFT)
        ttk.Label(bomb, text="第一名领先第三名超过此值时点亮炸弹", foreground="#a6b8cf").pack(side=tk.LEFT, padx=10)
        header = ttk.Frame(outer)
        header.grid(row=4, column=0, sticky="ew", padx=(0, 20))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="队员名字 / 完整账号", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="基础倍率", style="Muted.TLabel", width=12).grid(row=0, column=1, padx=8, sticky="w")
        ttk.Label(header, text="", width=6).grid(row=0, column=2)
        scroll = ttk.Frame(outer)
        scroll.grid(row=5, column=0, sticky="nsew", pady=(6, 8))
        self.canvas = tk.Canvas(scroll, bg="#101827", highlightthickness=0, height=140)
        bar = ttk.Scrollbar(scroll, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.rows_frame = ttk.Frame(self.canvas)
        window = self.canvas.create_window((0, 0), window=self.rows_frame, anchor="nw")
        self.rows_frame.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(window, width=event.width))
        self.error = tk.StringVar()
        ttk.Label(outer, textvariable=self.error, foreground="#ffb1b1", wraplength=580).grid(row=6, column=0, sticky="ew")
        ttk.Label(outer, text="支持 50000、5w 或 5万。保存后立即更新排名，下次打开工具仍会保留。",
                  style="Muted.TLabel", wraplength=580).grid(row=7, column=0, sticky="ew", pady=(6, 10))
        footer = ttk.Frame(outer)
        footer.grid(row=8, column=0, sticky="ew")
        self.save_button = ttk.Button(footer, text="保存并应用", command=self.save, style="Accent.TButton")
        self.save_button.pack(side=tk.RIGHT)
        ttk.Button(footer, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=8)
        for name, multiplier in rules.items():
            self.add_row(name, multiplier)
        self.bind("<Escape>", lambda _: self.destroy())
        self.grab_set()

    def add_row(self, name="", multiplier="1.00"):
        frame = ttk.Frame(self.rows_frame)
        frame.pack(fill=tk.X, pady=4)
        frame.columnconfigure(0, weight=1)
        name_var = tk.StringVar(value=name)
        multiplier_var = tk.StringVar(value=multiplier)
        entry = ttk.Entry(frame, textvariable=name_var)
        entry.grid(row=0, column=0, sticky="ew")
        ttk.Entry(frame, textvariable=multiplier_var, width=12, justify=tk.RIGHT).grid(row=0, column=1, padx=8)
        record = (name_var, multiplier_var, frame)
        ttk.Button(frame, text="删除", width=6, command=lambda: self.remove_row(record)).grid(row=0, column=2)
        self.rows.append(record)
        if not name:
            entry.focus_set()
            self.after_idle(lambda: self.canvas.yview_moveto(1))
        return record

    def remove_row(self, record):
        self.rows.remove(record)
        record[2].destroy()

    def add_current_players(self):
        names = {name.get().strip().casefold() for name, _, _ in self.rows}
        for name, multiplier in self.current_players:
            name = name.strip()
            if name and name.casefold() not in names:
                self.add_row(name, multiplier)
                names.add(name.casefold())

    def save(self):
        rules, seen = {}, set()
        try:
            for index, (name_var, multiplier_var, _) in enumerate(self.rows, 1):
                name, multiplier = name_var.get().strip(), multiplier_var.get().strip()
                if not name and not multiplier:
                    continue
                if not name:
                    raise ValueError(f"第 {index} 行请填写队员名字，或删除这一行。")
                if name.casefold() in seen:
                    raise ValueError(f"队员“{name}”重复，请为每位队员保留一行。")
                if not multiplier:
                    raise ValueError(f"队员“{name}”的基础倍率不能为空。")
                seen.add(name.casefold())
                rules[name] = multiplier
            self.on_save(rules, self.bomb_threshold.get())
        except (ValueError, OSError) as exc:
            self.error.set("保存未成功：" + str(exc))
            return
        self.destroy()
