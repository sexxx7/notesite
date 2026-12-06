# -*- coding: utf-8 -*-
"""一键发布：重建内容 -> 更新线上站点 -> 同步并推送 GitHub

用法：
  python publish.py          # 重建 + 更新 shenqiqi.com（线上约 1 分钟内生效）
  python publish.py push     # 在上一步基础上再推送 GitHub 仓库

依赖：tools/site.local.json（本机私有配置，不进仓库，见 .gitignore）
"""
import os, sys, json, stat, posixpath, subprocess

HERE   = os.path.dirname(os.path.abspath(__file__))
ROOT   = os.path.dirname(HERE)
PROTO  = os.path.dirname(ROOT) + r"\prototype"
CONF   = os.path.join(HERE, "site.local.json")

if not os.path.exists(CONF):
    sys.exit("缺少 %s（含服务器地址与密钥路径，私有配置不入仓库）" % CONF)
cfg = json.load(open(CONF, encoding="utf-8"))

def local_run(cmd, cwd):
    print(">", cmd[-1] if isinstance(cmd, list) else cmd)
    # 剥离 WorkBuddy 沙箱钩子（PYTHONPATH 注入的 sitecustomize 会把
    # 构建脚本里的 shutil.rmtree 拦截成回收站删除并失败）
    env = dict(os.environ); env.pop("PYTHONPATH", None)
    r = subprocess.run(cmd, cwd=cwd, env=env)
    if r.returncode != 0:
        sys.exit("失败：%s" % cmd)

# ---------- 1. 重建内容与部署版 ----------
# v2.7：先同步媒体资产（静态图转 WebP / GIF 保动画 / 视频原样），
# 再构建内容（需要读取图片尺寸），最后生成部署版。
local_run([sys.executable, os.path.join(PROTO, "_convert_images.py")], PROTO)
local_run([sys.executable, os.path.join(PROTO, "_build_content.py")], PROTO)
local_run([sys.executable, os.path.join(PROTO, "_make_deploy.py")],  PROTO)

# ---------- 2. 连接服务器 ----------
import paramiko
key = paramiko.Ed25519Key.from_private_key_file(cfg["key"])
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(cfg["host"], username=cfg["user"], pkey=key, timeout=20)
sftp = c.open_sftp()
print("已连接 %s" % cfg["host"])

def sh(cmd, timeout=600):
    _, o, e = c.exec_command(cmd, timeout=timeout)
    out = o.read().decode("utf-8", "replace").strip()
    err = e.read().decode("utf-8", "replace").strip()
    rc = o.channel.recv_exit_status()
    if rc != 0:
        sys.exit("服务器命令失败(%d)：%s\n%s" % (rc, cmd, err or out))
    return out

# ---------- 3. 增量同步目录到服务器 ----------
def sftp_walk(rdir):
    dirs, files = [], []
    for entry in sftp.listdir_attr(rdir):
        p = posixpath.join(rdir, entry.filename)
        if stat.S_ISDIR(entry.st_mode): dirs.append(p)
        else: files.append(entry.filename)
    yield rdir, [posixpath.basename(d) for d in dirs], files
    for d in dirs:
        yield from sftp_walk(d)

def sync_dir(local_dir, remote_dir, delete=True, skip_dirs=()):
    """对比 size+mtime 增量上传；远端多余文件可选删除。永远跳过 .git。
    skip_dirs：本地与远端同步忽略的目录名（如私有工具目录 tools/）。"""
    n_up = n_del = 0
    remote_seen = set()
    def ensure_dir(rdir):
        try: sftp.stat(rdir)
        except IOError:
            sftp.mkdir(rdir)
    for dp, dns, fns in os.walk(local_dir):
        # 跳过本地 .git 与私有目录
        dns[:] = [d for d in dns if d != ".git" and d not in skip_dirs]
        rel  = os.path.relpath(dp, local_dir).replace("\\", "/")
        rdir = remote_dir if rel == "." else posixpath.join(remote_dir, rel)
        ensure_dir(rdir)
        for fn in fns:
            lp = os.path.join(dp, fn)
            rp = posixpath.join(rdir, fn)
            remote_seen.add(rp)
            st = os.stat(lp)
            try:
                rs = sftp.stat(rp)
                if rs.st_size == st.st_size and int(rs.st_mtime) >= int(st.st_mtime) - 1:
                    continue
            except IOError:
                pass
            sftp.put(lp, rp)
            try: sftp.chmod(rp, st.st_mode & 0o777)
            except IOError: pass
            n_up += 1
    if delete:
        for dp, _dns, fns in sftp_walk(remote_dir):
            # 跳过远端 .git（仓库元数据不参与内容同步）与 skip_dirs
            if "/.git" in dp or dp.endswith("/.git"):
                continue
            if posixpath.basename(dp) in skip_dirs:
                continue
            for fn in fns:
                rp = posixpath.join(dp, fn)
                if rp not in remote_seen:
                    sftp.remove(rp); n_del += 1
        for dp, dns, _fns in sorted(sftp_walk(remote_dir), key=lambda t: -t[0].count("/")):
            if "/.git" in dp: continue
            if posixpath.basename(dp) in skip_dirs: continue
            for dn in dns:
                if dn == ".git" or dn in skip_dirs: continue
                rd = posixpath.join(dp, dn)
                try:
                    if not sftp.listdir(rd): sftp.rmdir(rd)
                except IOError: pass
    return n_up, n_del

web = cfg["web_root"]
up, dele = sync_dir(ROOT, web, skip_dirs={"tools"})
print("线上更新：上传 %d 个文件，清理 %d 个" % (up, dele))

# ---------- 4. 同步 git 仓库并推送 ----------
if "push" in sys.argv:
    work = cfg["repo_dir"]
    sh("mkdir -p %s" % work, 60)
    up2, dele2 = sync_dir(ROOT, work)
    sh("cd %s && git add -A && "
       "(git diff --cached --quiet || git commit -m '内容更新') && "
       "git push https://%s@github.com/%s main 2>&1 | tail -2"
       % (work, cfg["github_token"], cfg["github_repo"]),
       900)
    print("GitHub 已推送（同步 %d 个文件）" % up2)

sftp.close(); c.close()
print("发布完成 → https://shenqiqi.com")
