"""路径与全局常量（只读）。"""
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent          # v3/
DATA = BASE / "data"
CLIPS = DATA / "clips"
JOBS = DATA / "jobs"
TMP = DATA / "tmp"
OUT = DATA / "output"
REPO = BASE.parents[3]                                  # v3 -> bin -> Circle38 -> Log -> 仓库根
FFMPEG_PY = REPO / "Tool" / "ffmpeg.py"
TREE_FILE = DATA / "tree.json"
LEDGER_FILE = DATA / "ledger.json"
CHANNEL_FILE = BASE / "channels.json"
PROMPTS_FILE = BASE / "prompts.json"   # 通用提示词注册表（按通道类别的提示词按钮，唯一来源）
CRED_FILE = REPO / "Skill" / "hub" / "generation" / "runninghub" / "credential.txt"

for _d in (DATA, CLIPS, JOBS, TMP, OUT):
    _d.mkdir(parents=True, exist_ok=True)

# 通道类别：生成通道三栏位 + 剪辑通道（同一注册文件管理）
GEN_KINDS = ("t2i", "i2i", "flf")
EDIT_KINDS = ("align", "loop")   # 剪辑通道：本地 ffmpeg，零积分，无 webappId
KINDS = GEN_KINDS + EDIT_KINDS
PARAMS = ("resolution", "aspect", "fps")
DEFAULT_OPTION_KEYS = {"resolution": "resolutions", "aspect": "aspects", "fps": "fps"}
DEFAULT_PARAM_LABELS = {"resolution": "分辨率", "aspect": "比例", "fps": "帧率"}

BUDGET = 500.0
CANVAS = (768, 416)  # 全树统一画布 = 视频通道（flf）固定输出；子节点首尾帧从中抽帧
BASE_URL = "https://www.runninghub.cn"
