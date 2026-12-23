"""DJ Filter and post-processing labels."""

TRANSLATIONS = {
    "音频可视化": "Audio visualization",
    "在画面中央显示随音乐跳动的圆环。需要音频输入，关闭后处理也能使用。":
        "Show a ring that reacts to music. Requires audio input and works with post-processing turned off.",
    "调整频谱的强度。设为 0 时不显示。": "Adjust spectrum intensity. Set to 0 to hide.",
    "左右镜像": "Mirror",
    "把左侧画面翻转到右侧。强度越高，左右越对称。":
        "Reflect the left side onto the right. Higher intensity increases symmetry.",
    "把左侧画面翻转到右侧。强度越高，左右越对称。\n\n强度：0 无效果，100 最强":
        "Reflect the left side onto the right. Higher intensity increases symmetry.\n\n0 is off, 100 is full intensity.",
    "自动联动（随音乐触发）": "React to music",
    "关掉则效果只随能量变化，不跟事件": "When off, effects follow energy only and ignore music events.",
    "自动：根据能量自动挑选 2~3 个合适的效果并随高潮增强\n手动：自己逐个开效果、调强度":
        "Auto picks 2–3 effects based on energy. Manual lets you choose effects and adjust each intensity.",
    "联动模式": "Knob mode",
    "每次抽取": "Effects per turn",
    "每次同时抽取几个不同的效果。可用效果不足时全部使用。数量越多，渲染负担越大。":
        "How many different effects to apply together. If fewer are available, all are used. More effects take more processing power.",
    "旋钮从中间向左拧时使用的效果。": "Effect applied when turning left from center.",
    "旋钮从中间向右拧时使用的效果。": "Effect applied when turning right from center.",
    "只从勾选的效果中抽取。回到中间停稳后再拧，会重新抽取。取消全选可停止随机效果。":
        "Choose from checked effects. Rest at center and turn again to redraw. Clear all to stop random effects.",
    "不使用 DJ 旋钮控制画面。": "Ignore the DJ knob.",
    "左右旋转分别使用指定的效果。": "Assign a different effect to each direction.",
    "从勾选的效果中随机抽取，转动时只改变强度。": "Pick from checked effects. Turning changes only intensity.",
    "关闭后，自动效果、手动效果和 DJ Filter 都会停止。": "Turn off to stop automatic, manual and DJ Filter effects.",
    "显示当前生效的效果和实际强度。": "Shows active effects and their current intensity.",
    "DJ Filter 联动": "DJ Filter link",
    "DJ Filter · 本屏": "DJ Filter · This screen",
    "DJ Filter · 全局": "DJ Filter · Global",
    "DJ Filter · 跟随源屏": "DJ Filter · From source",
    "固定效果": "Fixed effect",
    "随机效果": "Random effect",
    "左旋": "Turn left",
    "右旋": "Turn right",
    "选择随机效果": "Choose random effects",
    "旋钮直接控制效果强度，不受全局强度影响。回中恢复原设置。":
        "The knob overrides global intensity. Center it to restore the original settings.",
    "径向模糊": "Zoom blur",
    "镜头扭曲": "Lens distortion",
    "黑白渐变": "Monochrome fade",
    "从画面中心向外拉伸运动轨迹": "Stretch motion outward from the center.",
    "弯曲边缘，保持画面中心稳定": "Curve the edges while keeping the center fixed.",
    "逐渐去色，最大强度时为纯黑白": "Gradually remove color, reaching grayscale at full strength.",
}
