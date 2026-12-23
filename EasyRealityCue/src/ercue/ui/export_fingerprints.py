"""原包复用、内存缓存及导出前补算。"""
import logging
import os
from ercue.model import fp_pack, package_assets
from . import identity_scan

log = logging.getLogger(__name__)


class FingerprintExportMixin:
    @staticmethod
    def _fixup_audio_path(s, idx, idt, path) -> str:
        """**纠正 `track_audio` 的错绑**（用户 2026-10-18："为什么导出不带指纹"）。

        现场根因：`track_audio` 是**按曲目序号（index）**存的，而序号会随
        "删曲目 / 调顺序 / 重新导入"变化 ⇒ 序号一挪，映射就整体错位（实测三首曲目
        分别指向了错的音频文件），导出时"现算签名 ≠ 码表里的 fp_id" ⇒ 指纹被跳过。

        这里做**最保守的自愈**：只有在
          · 当前路径的 basename ≠ 曲目记录的 `identity.file_name`，且
          · 在已知目录里**确实找到了同名文件**
        时才改用那个文件（并把 `track_audio` 一并纠正）。
        找不到就原样返回 —— 绝不猜、绝不把"另一个版本"当成本曲目。
        """
        try:
            fn = str(getattr(idt, "file_name", "") or "").strip()
            if not fn:
                return path
            if path and os.path.basename(str(path)) == fn:
                return path
            dirs = []
            for v in (getattr(s, "track_audio", None) or {}).values():
                d = os.path.dirname(str(v or ""))
                if d and d not in dirs:
                    dirs.append(d)
            for v in (getattr(s, "media_paths", None) or {}).values():
                d = os.path.dirname(str(v or ""))
                if d and d not in dirs:
                    dirs.append(d)
            if getattr(s, "dir", ""):
                d = str(s.dir)
                if d and d not in dirs:
                    dirs.append(d)
            for d in dirs:
                cand = os.path.join(d, fn)
                if os.path.isfile(cand):
                    try:
                        s.track_audio[int(idx)] = cand
                    except Exception:                          # noqa: BLE001
                        pass
                    log.info("纠正曲目音频绑定：index=%s ⇒ %s", idx, cand)
                    return cand
        except Exception:                                      # noqa: BLE001
            pass
        return path

    def _read_packs(self, sheet, path):
        ids = {t.identity.fp_id for t in sheet.tracks if t.identity.fp_id}
        if not ids:
            return {}
        return self._run_bg_with_progress(
            lambda cb: package_assets.read_fingerprints(path, ids, cb), "正在核对音频指纹")

    def _export_fp_targets(self):
        s = self.session
        targets, failures = [], []
        if s.fp_source and any(t.identity.fp_id and t.identity.fp_id not in s.fp_packs
                               for t in s.sheet.tracks):
            try:
                s.fp_packs.update(self._read_packs(s.sheet, s.fp_source))
            except (ValueError, OSError) as exc:
                self._log("原码表指纹不可用：" + str(exc))
        for idx, track in enumerate(s.sheet.tracks):
            idt = track.identity
            name = idt.title or idt.file_name or "曲目 %d" % (idx + 1)
            fid = idt.fp_id
            if not fid:
                failures.append((name, "尚未完成指纹分析，请选中该曲目后等待分析完成"))
                continue
            if fid in s.fp_packs:
                continue
            path = self._fixup_audio_path(s, idx, idt, s.track_audio.get(idx, ""))
            if not path or not os.path.isfile(path):
                failures.append((name, "缺少原始音频和可复用的指纹"))
                continue
            targets.append((idx, fid, path))
        return targets, failures

    def _collect_export_fp(self) -> tuple:
        """导出前汇总指纹包 → `({fp_id: 打包字节}, 说明文字)`。

        ★ 为什么要有这一步（用户原话「理论来讲 era 导入就应该要识别到」）：
          `.ercue` 里只写 `identity.fp_id`（**16 个字符的摘要**），演出端拿它认不出音频。
          把**完整哈希序列**（`fp_pack` 格式）带进包，演出端导入后灌进自己的指纹库
          ⇒ 歌不在那台机器上，放歌也能认出来。

        ★ 优先走**身份扫描时的内存缓存**（`identity_scan.HASH_CACHE`）：
          命中 ⇒ 导出时直接 `pack_hashes`（几十 ms），**不重新解整曲**
          （2.7 s/首 × N 会明显拖慢导出）。没扫过的曲目才**后台线程补算 + 进度条**
          （`_run_bg_with_progress`，无头模式同步跑）。

        ★ 失败**绝不阻断导出**：算不出的曲目只是"包里少一个成员"，提示写在日志/状态行。
        """
        targets, failures = self._export_fp_targets()
        packs = {t.identity.fp_id: self.session.fp_packs[t.identity.fp_id]
                 for t in self.session.sheet.tracks if t.identity.fp_id in self.session.fp_packs}
        todo = []
        reasons = {}          # fp_id → 为什么没算出来（给用户看，也给日志看）
        for idx, fid, path in targets:
            hashes = identity_scan.cached_hashes(path, fid)
            if hashes:
                try:
                    blob = fp_pack.pack_hashes(hashes)
                except Exception as e:                     # noqa: BLE001
                    log.exception("打包指纹失败（走补算）：%s", path)
                    self._log("⚠ 曲目「%s」的指纹打包失败：%s: %s"
                              % (os.path.basename(path), type(e).__name__, e))
                    blob = b""
                if blob:
                    packs[fid] = blob
                    continue
            todo.append((idx, fid, path))

        if todo:
            self._log("有 %d 首曲目的指纹还没算过 ⇒ 导出前补算（后台进行，不影响操作）…"
                      % len(todo))
            try:
                got, why = self._run_bg_with_progress(
                    lambda cb: self._compute_fp_packs(todo, cb),
                    "正在计算 %d 首曲目的音频指纹…" % len(todo))
            except Exception as e:                         # noqa: BLE001
                log.exception("补算曲目指纹失败（不影响导出）")
                self._log("⚠ 补算曲目指纹失败：%s: %s" % (type(e).__name__, e))
                got, why = {}, {t[1]: "%s: %s" % (type(e).__name__, e) for t in todo}
            packs.update(got or {})
            for _idx, _fid, _p in todo:
                if _fid not in (got or {}):
                    reasons[_fid] = ((why or {}).get(_fid) or "未算出（原因不明）")

        self.session.fp_packs.update(packs)
        for idx, fid, path in targets:
            if fid in packs:
                continue
            failures.append((os.path.basename(str(path or "")) or ("fp_id=%s" % fid),
                             reasons.get(fid, "未算出（原因不明）")))
        note = "（%d 首缺失）" % len(failures) if failures else ""
        return packs, note, failures

    @staticmethod
    def _compute_fp_packs(targets, progress_cb=None) -> tuple:
        """**后台线程**为 `targets` 逐首解码 + 算哈希 + 打包 → `{fp_id: 字节}`。

        `targets` = `[(index, fp_id, 音频路径), ...]`（见 `_export_fp_targets`）。
        每首：`identity_scan.compute_hashes()`（= 与身份扫描**完全同一条**解码/STFT 路径）
        → 断言签名 == 码表里的 `fp_id`（音频被换过就不写，否则演出端会认错歌）
        → `fp_pack.pack_hashes()`。

        ⚠ 逐首算完**立刻丢掉 hashes**，只留打包字节（打包后约 500 KB/首，比哈希序列小得多）。
        单首失败只记日志，**不抛、不影响其他曲目、不阻断导出**。
        """
        out, why = {}, {}
        total = max(1, len(targets))
        for i, item in enumerate(targets):
            try:
                _idx, fid, path = item
            except (TypeError, ValueError):
                continue
            name = os.path.basename(str(path or ""))
            if progress_cb is not None:
                try:
                    progress_cb(i, total, name)
                except Exception:                          # noqa: BLE001
                    pass
            try:
                hashes, sig = identity_scan.compute_hashes(path)
                if not hashes:
                    # ★ 必须区分"文件读不了/解码失败"与"算法问题"：`compute_hashes`
                    #   自己不抛（返回空），所以这里要再探一次文件是否存在。
                    _why = ("音频文件不存在" if not os.path.isfile(path)
                            else "解码/算哈希失败（详见 ercue.log）")
                    log.warning("补算指纹为空（跳过）：%s ⇒ %s", path, _why)
                    why[fid] = _why
                    continue
                if sig != fid:
                    # 音频文件被换过 / 与码表记录的不是同一份 ⇒ 写进去反而让演出端认错歌
                    log.warning("指纹校验不符（码表 %s ≠ 现算 %s），不写该曲目：%s",
                                fid, sig, path)
                    why[fid] = "音频文件与码表记录不一致（现算 %s ≠ 码表 %s）" % (sig, fid)
                    continue
                blob = fp_pack.pack_hashes(hashes)
                if blob:
                    out[fid] = blob
                    # ★ 顺手回填内存缓存：用户点"重试"就不用再算一遍（8 秒/首）
                    try:
                        identity_scan.HASH_CACHE.put(path, fid, hashes)
                    except Exception:                      # noqa: BLE001
                        pass
            except Exception as e:                         # noqa: BLE001
                log.exception("补算曲目指纹失败：%s", path)
                why[fid] = "%s: %s" % (type(e).__name__, e)
        if progress_cb is not None:
            try:
                progress_cb(total, total, "")
            except Exception:                              # noqa: BLE001
                pass
        return out, why
