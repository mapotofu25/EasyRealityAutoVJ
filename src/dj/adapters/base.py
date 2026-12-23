# -*- coding: utf-8 -*-
"""适配器接口：所有输入源只写 Hub，不做 UI/网络发送。"""


class Adapter:
    name = "base"

    def start(self):
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError

    def status(self):
        return {"name": self.name, "running": False, "detail": ""}
