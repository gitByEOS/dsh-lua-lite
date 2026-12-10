"""正文打印与底带共享的终端语义色。"""

INPUT_RULE = "#585858"
USER_BAR = "#373737"
REPLY_MARK = "⏺"
WORKED_MARK = "✻"
MUTED = "#858585"
TEXT = "#dddddd"
SELECTED = "#ffffff"
# Claude 选中行实色 rgb(188,228,255)。#b1b9f9 降到 256 色会落到 147，绿被吃掉，只剩蓝。
HIGHLIGHT = "#bce4ff"
ASK_ACCENT = "#56c7ce"
SUCCESS = "#42c732"
# Claude 深色主题的行底。增加行 rgb(34,92,43) 落到 256 色索引 22。
# 删除行 rgb(122,41,54) 会落到索引 89 的粉，或索引 88 的 rgb(135,0,0)，都比 Claude 的暗底更艳。
# 用索引 52，rgb(95,0,0)，只给文件更新补丁。
DIFF_ADD = "#225c2b"
DIFF_DEL = "#5f0000"
FAILED = "#e06c75"
# 16 色亮紫／亮红。24 位 #af87ff／#ff6b80 里的 2 会被当成暗色，107 会被当成亮白底。
MODE_ACCEPT = "bright_magenta"
MODE_BYPASS = "bright_red"
CANCELLED = "#e5c07b"
PULSE_COLORS = ("#6d2a1c", "#b8442a", "#e26b43", "#d9875c", "#cf9971")
PULSE_FRAMES = (0, 1, 2, 3, 4, 3, 2, 1, 0)
ANIMATION_INTERVAL = 0.22
