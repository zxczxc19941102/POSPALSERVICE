# 银豹后台软件版

Windows 桌面工具，用于管理银豹账号后台资料。界面使用 Tk/ttk；网络和文件 IO 由后台任务执行，界面更新回到主线程。

## 主要功能

- 登录、账号历史、行业读取与切换、试用资格查询。
- 商品、会员、促销活动、小程序装修和后台资料查询；列表支持搜索、排序及详情查看。
- 经营报表、库存和货流查询。
- 收银员权限读取与设置；商品、会员可从右键菜单单条删除，提交前会再次核对并要求确认。
- 营销模块提供已适配的查询、编辑、删除和部分新增表单。未适配或无法核验的后台规则会禁用，不以猜测参数提交。
- 手机、邮箱绑定使用基本资料区的原生分步控件；密码及验证码仅存于本次流程内存，取消、停止、切换账号后清除。短信仍需用户手动完成官方安全滑块；需要微信身份验证的账号暂不支持原生绑定，不会绕过验证。
- 联系地址在基本资料区内编辑，复用后台地址搜索及保存契约；修改文字后必须重新选择后台定位，保存仅刷新基本资料。原生界面不包含官方地图拖拽。
- 主窗口尺寸保持不变；基本资料使用固定视口，绑定步骤、长提示和长地址在区域内滚动，整体内容超高时可滚动查看，支持鼠标滚轮。
- 仅保留 GOLD 皮肤。偏好及账号历史保存在 `%APPDATA%\PospalIndustrySwitcher\config.json`。

涉及服务器写入的操作只在用户明确确认后发起。结果不确定时不会自动重试；已经发出的请求无法保证撤回。离线测试通过不等于真实后台写入已完成端到端验收。

## 运行

**普通使用：**从 GitHub Releases 下载最新版本 EXE，双击运行，无需安装 Python。

**源码运行：**Windows + Python 3.12，在项目目录执行：

```powershell
python -m pip install -r requirements.txt
python main.py
```

## 测试与打包

测试必须通过项目静默入口执行，不要直接运行会创建交互窗口的测试或 WebView 探针：

```powershell
python tests/run_tests_silent.py --pattern test_io_responsiveness.py
python tests/run_tests_silent.py --pattern test_webview_responsiveness.py
python tests/run_tests_silent.py
```

发布构建使用既有成功版本入口；脚本会运行全量测试、构建、签名和隔离启动检查：

```powershell
python build_assets/build_all.py
```

Release 标题格式为 `pospal_desktop_Vx.y`，失败构建不会递增成功版本。签名为项目自签名证书，其他电脑可能提示未知发布者。

## 数据与凭证

不要将账号密码、Cookie、Token、签名私钥或密码提交到 Git。EXE 通过 GitHub Releases 分发，构建缓存、临时测试输出和本机签名文件不纳入版本控制。
