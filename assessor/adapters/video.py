"""影片（mp4、mov）：場景切換點抽圖、音量、片長。ffmpeg 的做法在 ingest。"""
from . import Adapter, Content, Image, LinkRule, broken_file
from .. import ingest
from ..common import AssessorError

_DAMAGED = ("檔案不是 MP4 影片", "讀不到影片的長度或畫面", "影片處理失敗，檔案可能損壞", "抽不到任何畫面")


def read(paths, ctx) -> Content:
    try:
        return _read(paths, ctx)
    except AssessorError as e:
        if str(e) in _DAMAGED:
            raise AssessorError(broken_file(paths[0].suffix)) from None
        raise


def _read(paths, ctx) -> Content:
    src = paths[0]
    clean = ctx.tmp / "clean.mp4"
    if src.suffix.lower() == ".mov":
        converted = ctx.tmp / "converted.mp4"
        ingest._ffmpeg(["-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy", "-c:a", "aac",
                        "-y", str(converted)])
        src = converted
    frames, metrics, problems, transcript = ingest.analyze_video(src, clean, ctx.tmp / "shots")
    if len(paths) > 1:
        problems.append("有好幾支影片，只看第一支")
    return Content(images=[Image(path=p, time=t) for t, p in frames], metrics=metrics, problems=problems,
                   video=clean, transcript=transcript)


ADAPTER = Adapter(
    id="video", name="影片", extensions=(".mp4", ".mov"), view="video", read=read,
    links=(LinkRule(host="canva.com", pattern=r"/design/([A-Za-z0-9_-]{8,20})", platform="canva",
                    formats=("mp4", "pdf")),),
    metrics={"duration": "影片秒數", "width": "寬", "height": "高", "has_audio": "有聲音", "mean_volume_db": "平均音量",
             "silence_ratio": "靜音比例", "scene_count": "畫面段數"},
    guide="圖片是場景切換點與等間隔抽的畫面，每張有時間；逐字稿不一定有，聲音本身聽不到。")
