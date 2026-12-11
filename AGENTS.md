# 项目开发强制要求

- IO 交互不得导致界面卡顿。网络请求、配置读写、文件读取、子进程等待等阻塞操作不得在 Tk 主线程执行；UI 更新只能回到主线程。
- 每次代码开发结束，只要涉及 IO 交互，必须执行一次 IO 响应性回归检测。使用可控慢 IO 注入和主线程心跳监测，检查进度、取消、切换操作仍可响应。
- 发现卡顿后必须先优化，再重复检测；不得删除或降低失败测试门槛来制造通过。
- 提交或交付前运行：`python tests/run_tests_silent.py`。IO 专项：`python tests/run_tests_silent.py --pattern test_io_responsiveness.py`。
- 测试仅使用隔离配置和合成数据，默认在隔离 Windows 桌面后台执行，不抢焦点、不操作真实鼠标，不将模拟测试说成真实后台功能全部通过。
- 维持现有 GUI 技术栈、业务行为和布局；不提交账号密码、Cookie、Token。新增生产依赖、删除文件或修改 CI/CD 前先征求同意。

- 涉及后台 WebView 子窗口的改动，还必须执行 `python tests/run_tests_silent.py --pattern test_webview_responsiveness.py`，检测真实 WebView2 的窗口显示、原生消息循环和可编辑输入，不能仅用 Tk 心跳或 Mock 启动代替。
