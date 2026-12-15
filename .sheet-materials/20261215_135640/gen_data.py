# -*- coding: utf-8 -*-
"""把勾选清单结构化成 JSON 素材，避免手工转义 PowerShell 命令里的反斜杠。"""
import json
from pathlib import Path

items = [
    # id, 阶段, 勾选项, 默认状态, 命令/操作要点, 怎么算完成
    (1, "开工前", "机器是 Windows 10/11 x64（脚本用了 ctypes.windll、winsound、tasklist，Linux/Mac 跑不了）", "未开始", "—", "—"),
    (2, "开工前", "能访问外网（无外网走附录离线包）", "未开始", "—", "有外网直接下一步；无外网跳到附录三行"),
    (3, "开工前", "手头备好：远端网址、测试账号、密码、租户码", "未开始", "—", "四样齐全；密码不写进配置文件"),
    (4, "开工前", "记下目标仓库根目录，PowerShell 里设 $REPO 变量", "未开始", r"$REPO = 'D:\work\lesson-appointment_saas'   # ← 改成实际路径", "变量已设，后续命令全部复用"),
    (5, "第1步 装 Python", "从 python.org 下载安装 Python 3.12.14 x64", "未开始", "安装时勾选 Add python.exe to PATH；验证：python --version", "输出 Python 3.12.x（3.12 其他小版本也行）"),
    (6, "第2步 拷项目", "把仓库拷到 $REPO，确认脚本、选择器、音频都在，层级不变", "未开始", "Test-Path \"$REPO\\doc-develop\\11-培训推广\\网页录制\\脚本\\record.py\"\nTest-Path \"$REPO\\doc-develop\\11-培训推广\\网页录制\\脚本\\selectors\\login.json\"\nTest-Path \"$REPO\\doc-develop\\11-培训推广\\音频\\E01_S01.wav\"", "三项均 True；不要只拷「网页录制」子目录，run.bat 要向上 4 级找仓库根"),
    (7, "第3步 建虚拟环境", "建 .venv-video 并按精确版本装依赖", "未开始", "Set-Location $REPO\npython -m venv .venv-video\n& \"$REPO\\.venv-video\\Scripts\\python.exe\" -m pip install --upgrade pip==25.0.1\n& \"$REPO\\.venv-video\\Scripts\\python.exe\" -m pip install playwright==1.65.2 imageio-ffmpeg==0.8.2 greenlet==3.5.6", "版本确认输出 3.12.x 1.65.2 0.8.2；不要执行 playwright install chromium"),
    (8, "第4步 装 Edge", "安装 Microsoft Edge 稳定版到默认位置", "未开始", "Test-Path 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'", "True；装到别处要补 settings.py 的 EDGE_CANDIDATES 并写原因注释"),
    (9, "第5步 填配置", "编辑 config.local.json，填网址与账号", "未开始", "{\n  \"url\": \"https://你的远端地址\",\n  \"account\": \"你的测试账号\"\n}", "文件已保存；密码不写文件，运行时界面输入"),
    (10, "第5步 填配置", "编辑 config/environments.json 的 baseUrl", "未开始", "把 \"baseUrl\": \"https://<远端主机>\" 换成实际地址", "已替换；entrypoints 路径一般不用改"),
    (11, "第6步 清运行时状态", "删除 state/recording_progress.json", "未开始", "删除 state\\recording_progress.json（若整目录连 state 一起拷过来才需要）", "台账会从本地日志重新回填；代价是人工标记丢失"),
    (12, "第6步 清运行时状态", "删除 state/sessions 里的登录态文件", "未开始", "删除 state\\sessions\\ 下所有文件", "异地重新登录一次，token/cookie 不跨机带"),
    (13, "第6步 清运行时状态", "删除 state/edge-profile 整个目录", "未开始", "删除 state\\edge-profile\\ 整个目录", "常驻窗口重建 profile"),
    (14, "第6步 清运行时状态", "删除 state/console.lock 残留锁", "未开始", "删除 state\\console.lock（若有）", "state 下只剩下次运行新生成的文件"),
    (15, "第7步 验证", "依次执行四条验证命令", "未开始", "① py_compile（Python 内 glob）\n② --check-config --shot $shots\n③ 控制台 record.py\n（命令原文见清单 md 第 7 步）", "py_compile OK；静态校验 0 条告警、exit 0；控制台能打开"),
    (16, "第7步 验证", "实录验证：先登录镜再短镜，确认三件事", "未开始", "先录一个登录镜存会话，再录任意短镜", "只启一个 Edge 窗口、镜头间不回登录页；mp4 时长±1s；重开控制台台账状态还在"),
    (17, "附录·离线包（无外网才做）", "本机准备离线 wheel 包", "不适用", "python -m pip download --dest 录制环境离线包 pip==25.0.1 playwright==1.65.2 imageio-ffmpeg==0.8.2 greenlet==3.5.6", "离线包约 250 MB"),
    (18, "附录·离线包（无外网才做）", "拷离线包 + Python 安装包 + Edge 离线包到异地", "不适用", "三样一起拷到异地", "三样齐全；不要直接拷 .venv-video 或 edge-profile"),
    (19, "附录·离线包（无外网才做）", "第3步改用离线安装命令", "不适用", "& \"$REPO\\.venv-video\\Scripts\\python.exe\" -m pip install --no-index --find-links .\\录制环境离线包 pip==25.0.1 playwright==1.65.2 imageio-ffmpeg==0.8.2 greenlet==3.5.6", "替代第3步的在线 pip install；Edge 离线包约 130 MB"),
]

qa = [
    ("Python venv not found", "run.bat 上溯 4 级是否正好是仓库根；.venv-video 是否建在 $REPO"),
    ("静态校验一堆 SELECTOR_NOT_FOUND", "selectors/ 目录是否被漏拷"),
    ("常驻窗口起不来、提示回退逐镜", "Edge 是否装在候选路径；EDGE_CANDIDATES 是否补了实际路径"),
    ("旁白没声音", "机器有无音频设备；音频\\E*.wav 是否拷全；无设备会静默降级但不影响出片"),
    ("登录页反复出现", "是否用便携版 Edge；state/edge-profile 是否被删到导致每次重新登录"),
    ("HTTPS 证书告警", "脚本已设 ignore_https_errors=True；确认远端地址在本机可达"),
]

out = Path(__file__).parent / "checklist.json"
payload = {
    "items": [{"id": a, "stage": b, "item": c, "status": d, "cmd": e, "done": f} for a, b, c, d, e, f in items],
    "qa": [{"symptom": a, "check": b} for a, b in qa],
}
out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", out, "items", len(items), "qa", len(qa))
