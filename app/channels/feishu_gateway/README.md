# feishu-gateway

Yonty Bot 自带的飞书长连接网关。它由 Yonty Bot 服务在本机按需启动，用来收发飞书事件和调用开放平台接口。

这是实例运行文件的一部分，不是独立 npm 包：`package.json` 标了 `private`，不发布、不单独安装使用。依赖版本由 `package-lock.json` 锁死；离线协议测试在 `test/`。
