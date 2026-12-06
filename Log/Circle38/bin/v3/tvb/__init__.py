"""TVB v3 后端包：树型构建工艺软件。

模块划分（单向依赖）：
    config   路径与常量
    store    树/账本/任务落盘（唯一状态持有者）
    channels 通道注册表与“三栏统一”判定（纯函数）
    rh       RunningHub HTTP 客户端
    jobs     任务队列与预算硬闸
    media    ffmpeg 归化/拼接/抽帧/诊断
    runners  三通道运行器（t2i / i2i / flf）
    compose  DFS 递归合成（多子、多级）
    api      HTTP 路由
"""
VERSION = "3.0"
