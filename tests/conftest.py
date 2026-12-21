import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 测试环境不触碰真实数据库（app.py 支持该环境变量覆盖）
os.environ["JOBTRACK_DB_URL"] = "sqlite://"
os.environ["JOBTRACK_CONFIG"] = str(Path(__file__).resolve().parents[1] / "config.example.yaml")
# 测试环境强制关闭分享模式（与私有 config 无关，保证确定性）
os.environ["JOBTRACK_SHARE"] = "0"
