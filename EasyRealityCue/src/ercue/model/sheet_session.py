"""单张码表的持久化状态和压缩撤销历史。"""
import json
import zlib
from .cuesheet import CueSheet

UNDO_CAP = 50


class SheetSession:
    """一张码表的全部状态：模型 + 素材目录 + dirty + 撤销栈 + 素材路径映射。

    **不 import Qt**，纯数据容器；切换码表只是换 `current_key`，不拼装字段。
    """

    def __init__(self, key, sheet, media_dir=""):
        self.key = key
        self.sheet = sheet
        self.dir = media_dir
        self.dirty = False
        self.undo = []                 # [json 快照]，上限 UNDO_CAP
        self.redo = []
        self.media_paths = {}          # clip_id -> 磁盘路径
        self.track_audio = {}          # 曲目 index -> 音频文件路径（导入音频时记下）
        # ★ T07（需求 11）：素材音轨波形数据 `{clip_id: WaveformData}`（**session 级缓存**，
        #   切码表各自独立；由 `window._ensure_clip_waves` 后台按需填充，重复开关不重算）
        self.clip_waves = {}
        self.backing_path = ""         # 导入/另存后的 .ercue 路径（导出默认落点）
        self.ti = 0
        self.view = {}
        self.fp_source = ""
        self.fp_packs = {}

    def remember(self, stack, ti):
        packed = zlib.compress(self.snapshot(ti).encode(), level=1)
        if not stack or stack[-1] != packed:
            stack.append(packed)
        while len(stack) > 1 and (len(stack) > UNDO_CAP or sum(map(len, stack)) > 32 * 1024**2):
            stack.pop(0)

    def restore_history(self, packed):
        self.load_snapshot(zlib.decompress(packed))

    def workspace_snapshot(self):
        data = json.loads(self.snapshot(self.ti))
        data["workspace"] = dict(version=2, directory=self.dir, backing_path=self.backing_path,
                                 dirty=self.dirty, view=self.view, fp_source=self.fp_source)
        return json.dumps(data, ensure_ascii=False)

    def snapshot(self, ti=None) -> str:
        """内部状态快照（**秒**坐标）—— 撤销栈专用，绝不用文件形态（§3.5）。

        ★ B3：除 `sheet` 外，**还把"当前曲目下标 + 音频/素材映射"一起快照** ——
        否则撤销后当前曲目会被打回第 1 首，且撤销后音频映射 / 身份会不同步。
        """
        return json.dumps({
            "sheet": self.sheet.to_state_dict(),
            "ti": int(ti if ti is not None else getattr(self, "ti", 0) or 0),
            "track_audio": {str(k): str(v) for k, v in (self.track_audio or {}).items()},
            "media_paths": {str(k): str(v) for k, v in (self.media_paths or {}).items()},
        }, ensure_ascii=False)

    def load_snapshot(self, snap):
        """从快照恢复。**兼容旧格式**（只含裸 `sheet` 的旧快照照常能恢复）。"""
        d = json.loads(snap)
        if not isinstance(d, dict) or not isinstance(d.get("sheet", d), dict) or not isinstance(d.get("sheet", d).get("tracks"), list):
            raise ValueError("快照缺少曲目列表")
        ws = d.get("workspace")
        if isinstance(ws, dict):
            self.dir = str(ws.get("directory") or "")
            self.backing_path = str(ws.get("backing_path") or "")
            self.fp_source = str(ws.get("fp_source") or self.backing_path)
            self.dirty = bool(ws.get("dirty"))
            self.view = ws.get("view") if isinstance(ws.get("view"), dict) else {}
        if isinstance(d, dict) and "sheet" in d:
            self.sheet = CueSheet.from_state_dict(d.get("sheet"))
            self.ti = max(0, int(d.get("ti") or 0))
            ta = d.get("track_audio")
            if isinstance(ta, dict):
                self.track_audio = {int(k): str(v) for k, v in ta.items()}
            mp = d.get("media_paths")
            if isinstance(mp, dict):
                self.media_paths = {str(k): str(v) for k, v in mp.items()}
        else:
            self.sheet = CueSheet.from_state_dict(d)   # 旧格式（裸 sheet 快照）
