"""Labels for the Mapping editor."""
TRANSLATIONS = {
    "输出画布（Mapping）": "Output canvas (Mapping)",
    "输出分辨率": "Output size", "自动排列": "Arrange", "适应窗口": "Fit layout",
    "导出 Mapping…": "Export Mapping…",
    "输出画布尺寸，最大 %d（2^14）": "Maximum canvas size: %d (2^14)",
    "把主屏/独立屏边对边横向排开": "Arrange screens side by side",
    "导出 mapping JSON + PNG 到指定目录": "Export Mapping JSON and PNG to a folder",
    "把这里的排版写入配置并立即生效": "Save and apply this layout now",
    "丢弃本次改动，恢复打开窗口时的排版": "Discard changes made in this window",
    "参与输出（拼进整合画布并发送）": "Include in combined output",
    "屏幕顺序（顶部在前）": "Screens (front first)",
    "画面预览": "Preview",
    "暂无画面，等待预览帧": "Waiting for preview frames",
    "置顶": "Top", "置底": "Bottom", "上移": "Up", "下移": "Down",
    "复用画面": "Reuse frame", "删除副本": "Remove copy",
    "参与输出": "Include in output", "锁定位置": "Lock position",
    "打开「画面预览」查看叠加。透明区域显示下层画面，棋盘格表示输出透明，不透明的黑色仍为黑色。\n"
    "拖动调整位置，右键开关「参与输出」。点击「应用」生效，取消则放弃修改。":
        "Enable Preview to see through transparent areas. The checkerboard marks transparent output. Opaque black stays black.\n"
        "Drag to move. Right-click to toggle output. Apply to save or Cancel to discard changes.",
    "不透明度": "Opacity", "水平镜像": "Mirror X", "垂直镜像": "Mirror Y",
    "位置 X / Y": "Position X / Y", "尺寸 W / H": "Size W / H",
    "旋转": "Rotation", "裁切 左 / 右": "Crop L / R", "裁切 上 / 下": "Crop T / B",
    "恢复源尺寸": "Reset size", "重置叠加": "Reset overlay", "画面副本": "Frame copy",
    "旋转 90°/270° 时显示宽高自动互换，不拉伸画面":
        "At 90°/270° the displayed width and height swap automatically without stretching the picture.",
    "复制屏由源屏派生，不单独设置叠加；主屏、独立屏和切分屏可互相叠加。":
        "Copy screens derive from their source and do not set overlays; main, independent and split screens can overlay each other.",
    "把叠加位置、尺寸、不透明度、前后顺序、裁切、旋转、镜像和锁定恢复默认（保留叠加目标和参与输出）":
        "Reset overlay position, size, opacity, order, crop, rotation, mirroring and lock to defaults (keeps target and include).",
    "叠加到「%s」的输出（本屏仍保留自己的输出）；需开启透明背景。":
        "Overlay onto “%s” output (this screen keeps its own output); enable a transparent background for this screen.",
    "叠加到「%s」（本屏仍保留自己的输出）；尺寸默认跟随屏幕大小。":
        "Overlay onto “%s” (this screen keeps its own output); size follows the screen by default.",
    "默认跟随屏幕大小；修改后按自定义尺寸显示":
        "Follows the screen size by default; edit to use a custom size.",
    "发送端名称：%s（同时叠加到「%s」输出）":
        "Sender name: %s (also overlaid onto “%s” output)",
    "输出配置已切换，请重新打开画布。": "Output configuration changed. Reopen Mapping.",
    "多路叠加": "Route overlays",
    "叠加到": "Overlay onto",
    "不叠加（独立输出）": "No overlay (own output)",
    "选一个目标屏后，本屏画面叠到它的输出上；位置/透明度等在「输出画布」调整。":
        "Pick a target to overlay this screen on its output; adjust position and opacity in Mapping.",
    "输出画布（多路 Mapping）": "Output canvas (multi-route Mapping)",
    "列表里点屏幕，再选「叠加到」；画布上可直接拖动叠加屏。":
        "Pick a screen in the list then choose Overlay onto; drag overlays directly on the canvas.",
    "屏幕": "Screen", "位置 X": "Position X", "位置 Y": "Position Y",
    "尺寸 W": "Size W", "尺寸 H": "Size H", "前后顺序": "Order",
    "应用": "Apply", "取消": "Cancel",
    "把这里的叠加设置写入配置并立即生效": "Save and apply these overlay settings now",
    "丢弃本次改动，恢复打开窗口时的设置": "Discard changes made in this window",
    "只有独立屏幕可以叠加到其他屏幕；这块屏可作为叠加目标。":
        "Only independent screens can overlay another screen; this screen can host overlays.",
    "选「叠加到」把本屏画面盖到目标输出上；需开启本屏透明背景。":
        "Choose Overlay onto to draw this screen on a target output; enable transparent background on this screen.",
    "叠加到「%s」：不单独占用 Spout/NDI/显示器；尺寸 0 表示用源屏尺寸。":
        "Overlay onto \"%s\": no separate Spout/NDI/display; size 0 uses the source size.",
}
