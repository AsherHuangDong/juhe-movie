"""聚合影库 4.0 —— 原生桌面客户端（Qt6，自定义播放器，无浏览器依赖）。

分层约定：
    domain   纯数据模型
    net      HTTP / HLS 解析等基础设施
    sites    各站点适配器（modules/ 代码站 + specs/ 声明式站）
    catalog  发现、搜索、详情、解析（对上层只暴露统一结构）
    downloads 下载队列
    library  本地片库
    ui       Qt 界面（页面 + 自定义播放器）
"""

__version__ = "4.0"
