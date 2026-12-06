# -*- coding: utf-8 -*-
"""一键发布：重建内容 -> 重建部署版 -> 提交推送

用法：双击运行，或命令行 `python publish.py`
带推送：python publish.py push
"""
import os, subprocess, sys, json

HERE = os.path.dirname(os.path.abspath(__file__))
PROTO = os.path.dirname(HERE) + r"\prototype"
GIT = True
PUSH = "push" in sys.argv

def run(cmd, cwd=None):
    print(">", " ".join(os.path.basename(c) if i == 0 else c for i, c in enumerate(cmd)))
    r = subprocess.run(cmd, cwd=cwd or HERE)
    if r.returncode != 0:
        sys.exit("失败：%s" % " ".join(cmd))

# 1. 重扫 Obsidian 库并重建渲染产物（# 规则由 _build_content.py 内置过滤）
run([sys.executable, os.path.join(PROTO, "_build_content.py")], cwd=PROTO)

# 2. 重建部署版（同时烘焙桌面上最新的 notesite-v*.json 导出配置，若版本更新）
run([sys.executable, os.path.join(PROTO, "_make_deploy.py")], cwd=PROTO)

# 3. git 提交
run(["git", "add", "-A"], cwd=HERE)
diff = subprocess.run(["git", "status", "--porcelain"], cwd=HERE,
                      capture_output=True, text=True).stdout.strip()
if not diff:
    print("内容无变化，无需提交")
else:
    # 用户导出配置版本号写进提交信息，便于回溯
    ver = ""
    try:
        import glob, re
        js = sorted(glob.glob(r"C:\Users\深七\Desktop\notesite-v*.json"))
        if js:
            ver = " conf v%s" % json.load(open(js[-1], encoding="utf-8")).get("version", "?")
    except Exception:
        pass
    run(["git", "commit", "-m", "内容更新%s" % ver], cwd=HERE)
    if PUSH:
        run(["git", "push"], cwd=HERE)
        print("已推送，约 1 分钟后线上生效")
print("发布流程结束")
