# 银豹后台 · 行业切换工具

Windows 桌面工具，支持账号登录、行业读取与切换，以及商品、会员、促销活动和小程序配置查询。
登录后自动识别账号后台分区，无需手动填写 beta 区号。

## 直接使用

1. 在本仓库 **Releases** 下载最新版 EXE，双击运行，无需安装 Python。
2. 输入自己的银豹账号、密码并登录。
3. 查看账号状态；需要修改行业时进入编辑并保存。
4. 在商品、会员、促销标签页点击对应“获取”按钮加载数据，搜索在已加载数据中完成。
   右键列表可查看详情，支持的列可点击表头排序。
5. “刷新数量”只更新商品数量、库存总量、总进价和总售价，不自动下载商品列表。
6. “停止全部”只取消当前任务，其他按钮保持启用；“升级试用30天”仍按当前账号后台资格启用或禁用。已加载数据和登录状态保留，可手动重新获取或刷新。
   已发出的请求可能等待返回或超时后才退出，不能撤回已提交的服务器操作。
7. “小程序装修”位于促销活动右侧，点击“获取小程序配置”，自动识别账号装修域名并读取支付、发布列表。
   支付、发布列表单击选中，再点同一行取消选中，右键或双击查看详情。
   有编辑入口时可查看支付参数，AppSecret 默认遮蔽；勾选明文后可右键复制密钥，隐藏时禁止复制；没有配置则显示“无”。
   发布列表展示后台实际状态，右键可查看已识别的发布接口信息；本工具不执行保存、提审或发布。

账号历史在账号框右键删除，仅删除本地记录。试用资格及到期时间以服务器返回为准。

## 源码运行

需要 Windows、Python 3.12（含 Tkinter）。在项目目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## 测试与打包

测试需要 `psutil`；打包还需要 PyInstaller、pefile，以及本机 UPX 和 Windows SDK 签名工具。
图标生成脚本另需 Pillow，仓库已提供图标，通常不必重新生成。

```powershell
.\.venv\Scripts\python.exe -m pip install psutil pyinstaller pefile
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B build_assets\build_all.py
```

打包前检查 `build_assets/build_all.py` 中 UPX、签名工具路径是否适合本机。
唯一正式打包入口会执行测试、签名验证、源码一致性检查和隐藏离线自检，不允许跳过门禁。
`release_version.json` 记录最后一次成功版本，成功后递增 0.1（V1.9 → V2.0）；失败不占版本。
EXE 和自动生成报告仅保留本地，安装包通过 GitHub Releases 发布，不提交到源码仓库。
自签名证书不等于公众信任，其他电脑仍可能出现 SmartScreen 提示。

## 文件与隐私

- `main.py`：主程序；`requirements.txt`：运行依赖。
- `tests/`：回归测试；`build_assets/`：打包、验收脚本及必要图标和版本资源。
- `release_version.json`：权威版本状态，不要删除或手工递增。
- 本地账号配置：`%APPDATA%\PospalIndustrySwitcher\config.json`，包含保存的账号和密码，请勿分享或提交。
- 小程序密钥不写入配置、报告或日志；切换账号会清空数据并关闭参数窗口。主动复制会写入系统剪贴板，请在使用后自行清理。
- 签名材料保存在被忽略的 `build_assets/sign/`，请勿上传证书私钥或凭证。
- 商品、会员、促销查询只读；行业保存及试用申请会提交服务器操作，请确认后使用。

本项目后台接口依赖银豹服务及账号权限。离线测试通过不代表真实账号登录或线上接口已验证。
