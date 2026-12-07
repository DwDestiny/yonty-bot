# 登录（功能文件的例子）

这是一份虚构的例子，应用叫“账本”，操作工具叫 `ctl`。照这个形状写，内容换成你仓库里真实的。

## 子功能

- 邮箱加密码登录
- 密码错 5 次锁 10 分钟
- “记住我”：关掉浏览器再开还在登录状态

## 怎么到这里（用户的角度）

- 没登录时打开任何页面，都会跳到 `/login`
- 右上角头像菜单 → 退出，回到 `/login`

## 用 ctl 怎么操作

```bash
./ctl doctor                                  # 先体检
./ctl open /login
./ctl fill '[aria-label="邮箱"]' demo@example.test
./ctl fill '[aria-label="密码"]' "$DEMO_PASSWORD"
./ctl click 'button[type=submit]'
./ctl wait-url /home --timeout 10
./ctl shot .factory/evidence/login-ok.png
```

看到这些才算好的：

- 地址变成 `/home`，页面上有“欢迎，demo”
- `./ctl db "select count(*) from sessions where user='demo'"` 比登录前多 1
- “记住我”：`./ctl restart-browser` 之后打开 `/home` 不跳回 `/login`

## 容易看错的地方

- 提交按钮点完会先变灰 1 秒左右，这时截图看着像卡住。等地址变了再截。
- 种子数据里没有被锁的账号。要测锁定，先连错 5 次；不要直接改数据库里的锁定字段，那不是用户走的路。
- 本机开发模式不发验证邮件，所以“忘记密码”在本机走不通。这一步写“到不了，缺邮件服务”，不算通过。
