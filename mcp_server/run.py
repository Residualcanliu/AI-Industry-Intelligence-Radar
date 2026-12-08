"""启动入口。

推荐用绝对路径直接跑这个文件，而不是 `python -m mcp_server`：
客户端的配置文件里通常没有工作目录的概念，`-m` 依赖 cwd 在项目根，
配错了会报 "No module named mcp_server"，而且错误信息很难看出原因。

这里手动把项目根插进 sys.path，所以在任何目录下启动都能跑。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp_server.server import main  # noqa: E402

if __name__ == "__main__":
    main()
