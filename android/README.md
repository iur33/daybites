# 食迹 Android 客户端

支持 Android 8 及以上。构建时指定自建站的 HTTPS 地址，首页、语音权限、草稿和升级检查都使用这个地址。没有设置地址时构建会停止。登录自己的站点后，手机和浏览器共用该账号的账本。

## Beta 4 语音输入

需配合包含语音接口和录音页面的网页版本。首次点麦克风时申请录音权限。WebView 只接受食迹 HTTPS 页面单独申请音频采集，拒绝相机、混合权限和其他来源。MODIFY_AUDIO_SETTINGS 用于 WebView 音频设备选择。旧版客户端可继续打字或拍照，语音输入需升级或使用支持录音的系统浏览器。

## Beta 3 启动恢复

启动首页每次限时 12 秒，超时、暂时的网络错误或服务端 5xx 可自动重试两次，分别等待 1 秒和 3 秒。三次超时约 40 秒后保留手动重连。检测到离线则等待恢复。重试新建 WebView，忽略上一轮回调。页面可用后取消定时任务，不自动重发记餐。Beta 1 用户若无法进应用，直接用同签名安装包覆盖安装。

## 模块

- `MainActivity` 只加载构建时指定的 HTTPS 站点。使用系统 WebView、系统相机与选图器。主页一次最多选三张照片。点缩略图可在本机裁剪，也可以写说明。发送后才上传识别，在对话顶部核对草稿，确认后才入账。食品库沿用网页原有自动识别行为。网络中断时保留已打开的页面，离线冷启动会等待重连，分析和账本写入不自动重放。
- `CaptureProvider` 为相机提供随机拍照路径，另为系统安装器提供只读更新包路径。相机回传后撤销临时授权，下次冷启动清理超过一小时的拍照缓存。没有申请相机、相册或存储权限。
- `assets/companion.js` 按已登录账号保存记餐输入框未发送文字，恢复期限 24 小时。仅在同一设备、同一账号打开输入框时恢复，退出登录时清除当前草稿。没有持久化待发送图片和未确认餐次。该模块依赖网页中记餐输入框的无障碍名称和账户页选择器，网页改版需同步测试。
- 「我的」中分别检查页面和应用更新。AppUpdater 通过固定 HTTPS 地址携带食迹登录 Cookie 获取版本和安装包，禁用重定向。安装前核对长度、SHA-256、包名、版本和签名。用户确认后调用系统安装器。

## 构建

准备 JDK 17 或更高版本、Android SDK Platform 36、Build Tools 36.0.0、zip、Python 3 和 OpenSSL。设置 `ANDROID_HOME` 指向 Android SDK。若 JDK 没有加入搜索路径，设置 `JAVA_HOME` 指向 JDK。

用自己的 HTTPS 域名替换下面的示例，在仓库根目录执行。构建产物位于 `output/android/`。

```sh
DAYBITES_PUBLIC_ORIGIN=https://food.example.org bash android/build.sh
```

`DAYBITES_PUBLIC_ORIGIN` 应和服务端的公开地址一致。使用小写域名或 IPv4，支持非默认端口，例如 `https://food.example.org:8443`。不要带路径、账号、密码或查询参数。脚本会生成本次构建专用的地址配置，无需手改 Java 和 JavaScript。

首次构建默认在 `~/.android/daybites-selfhost` 创建独立签名材料，请妥善备份。已有自建包需要覆盖安装时，用 `DAYBITES_SIGNING_DIR` 指向原来的签名目录。签名不同的同包名应用无法覆盖安装。不要分发签名材料。后续发布前在 `AndroidManifest.xml` 递增 `versionCode` 并更新 `versionName`。

## 向本站用户提供更新

后端通过 `DAYBITES_ANDROID_DIR` 定位安装包目录，默认是数据库旁的 `android-release/`。先把构建生成的 APK 按同目录 JSON 中的 `sha256` 值命名为 `<sha256>.apk`，复制到安装包目录，再把对应 JSON 发布为同一目录的 `current.json`。

在本站浏览器登录后打开 `/android` 即可下载。应用中的更新也从本站获取，检查通过后由用户确认安装。不要把安装包或签名材料放进网页静态资源目录。
