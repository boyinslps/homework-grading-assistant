"""圖片作品。每張圖算一頁。"""
from . import Adapter, Content, Image


def read(paths, ctx) -> Content:
    images = [Image(path=p, page=i) for i, p in enumerate(paths, 1)]
    return Content(images=images, metrics={"images": len(images), "page_count": len(images)})


ADAPTER = Adapter(id="image", name="圖片", extensions=(".jpg", ".jpeg", ".png"), view="gallery", read=read,
                  guide="沒有文字段落，只有圖片；圖裡的字請直接看圖，證據用 frame。")
