"""应用上下文：单例装配（store / registry / RH 客户端）。"""
from .store import Store
from .channels import Registry
from .rh import RHClient
from . import config as C

STORE = Store()
REG = Registry(C.CHANNEL_FILE)
RH = RHClient()
