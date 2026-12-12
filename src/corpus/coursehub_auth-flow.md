# 登录、权限、日志：三条主流程

下面三张时序图对应登录、权限校验、日志采集，另外补一段 Excel 导入导出。图里的类名都能在 `src/main/java/jhx/design/springboot/` 下找到，分支逻辑按代码实际行为画的，不是按设想的流程。

## 关键的几个类

| 类 | 位置 | 负责什么 |
|---|---|---|
| `ShiroConfig` | `config/` | 注册 `UserRealm` 和 `menu` 过滤器，定义 URL 过滤链 |
| `UserRealm` | `config/` | 查 `t_user`，校验加盐 MD5 密码 |
| `MenuAuthorizationFilter` | `config/` | 菜单级权限校验，按 `t_menu.url` 前缀匹配 |
| `LogAspect` | `aop/` | 切 Controller，写操作日志 |
| `AccessLogFilter` | `filter/` | 请求级日志，写访问日志 |
| `MD5Util` | `util/` | `MD5(明文 + salt)` |

## 一、登录

```mermaid
sequenceDiagram
    autonumber
    participant B as 浏览器
    participant C as UserController
    participant S as Shiro Subject
    participant R as UserRealm
    participant M as UserMapper
    participant DB as MySQL

    B->>C: GET /login（页面）
    C-->>B: 渲染登录页
    B->>C: GET /captcha
    C-->>B: 图片流 + 验证码写入 Session

    B->>C: POST /login（用户名/密码/验证码）
    C->>C: 比对 Session 中的验证码
    alt 验证码不符
        C-->>B: 回到登录页 + 错误提示
    else 验证码正确
        C->>S: login(UsernamePasswordToken)
        S->>R: doGetAuthenticationInfo(token)
        R->>M: selectByUsername
        M->>DB: SELECT ... FROM t_user
        DB-->>M: 用户行（含 salt / password）
        M-->>R: User
        R->>R: MD5(明文 + salt) 与库中密码比对
        alt 密码不符
            R-->>S: 抛 AuthenticationException
            S-->>C: 登录失败
            C-->>B: 错误提示
        else 密码正确
            R-->>S: 返回认证信息
            S-->>C: 登录成功
            C->>C: 按 uid 查 t_user_menu → t_menu 建菜单树，存入 Session
            C-->>B: 302 跳转 /home
        end
    end
```

几个点：

- 验证码在密码之前校验，这样密码不会被脚本一遍遍试；
- 密码不是明文，也不是裸 MD5，是 `MD5(明文 + 每用户独立 salt)`，盐跟着用户行一起存。所以两个人用同一个密码，库里的密文也不一样；
- 菜单树在登录时算一次放进 Session，后续请求直接读，不再查库。加菜单或改授权之后要重新登录才生效，这是这个做法的副作用。

## 二、权限校验

```mermaid
sequenceDiagram
    autonumber
    participant B as 浏览器
    participant F1 as Shiro authc
    participant F2 as MenuAuthorizationFilter
    participant SS as Session
    participant C as Controller

    B->>F1: 请求 /course/list
    alt 未登录
        F1-->>B: 302 → /login
    else 已登录
        F1->>F2: 放行到 menu 过滤器
        F2->>SS: 取当前用户菜单 url 集合
        SS-->>F2: ["/home","/course/list","/student/list",...]
        F2->>F2: requestURI 与菜单 url 做前缀匹配
        alt 命中
            F2->>C: 放行
            C-->>B: 200 正常渲染
        else 未命中
            F2-->>B: 302 → /login（无权限）
        end
    end
```

- `ShiroConfig` 里的过滤链是 `/**` → `authc,menu`；`/login`、`/register`、`/captcha` 和静态资源走 `anon`；
- `authc` 管有没有登录，`menu` 管能不能访问这个地址；
- 用前缀匹配不用精确匹配，是为了让 `/course/update?id=3`、`/course/delete?id=3` 这种带参数的地址，被 `/course/list` 那条菜单一起管住，不用每个动作建一条菜单；
- 代价：权限只能到页面 / 接口级，按钮级做不到。这点在 [database.md](database.md) 里也写了。

## 三、日志为什么走两条通道

```mermaid
sequenceDiagram
    autonumber
    participant B as 浏览器
    participant AF as AccessLogFilter
    participant LA as LogAspect
    participant C as Controller
    participant DB as MySQL

    B->>AF: 任意请求
    AF->>AF: 记录开始时间
    AF->>LA: 进入 Controller 调用
    LA->>C: proceed()
    C-->>LA: 返回视图/JSON
    LA->>LA: 取当前用户、类名.方法名、入参
    LA->>DB: INSERT INTO t_log
    LA-->>AF: 返回结果
    AF->>AF: 计算耗时，取 URI/Method/IP
    AF->>DB: INSERT INTO t_access_log
    AF-->>B: 响应
```

| | `t_log`（AOP） | `t_access_log`（Filter） |
|---|---|---|
| 从哪触发 | 方法调用，只覆盖 Controller | 请求进来，所有路径都算 |
| 记什么 | 谁做了哪个业务操作、入参快照 | 谁访问了哪个地址、耗时、IP |
| 拿来查什么 | "谁把这条成绩改了" | "这个接口为什么慢、被谁刷的" |
| 出错时 | 异常也会走切面，能记下失败的操作 | 只要请求进来就记，404 也记 |

没合成一套的原因很直接：操作日志要业务语义（"修改了 3 号学生的成绩"），只能从方法参数里拿；访问日志要 IP、耗时、URI，只有 Filter 拿得到。硬塞进一张表，会有一半字段常年为空，查的时候还得判空。

## 四、Excel 导入导出

`ExcelUtil` 包了 Apache POI，课程、学生、教师、成绩、日志五处共用：

- 导出：Controller 查列表 → `ExcelUtil.write(...)` 写 `Workbook` → 从 response 输出，文件名带时间戳；
- 导入：`MultipartFile` → `ExcelUtil.read(...)` 逐行解析 → 失败的行收集成清单返回页面。

导入没有做"一行失败就整批回滚"。课设场景下，用户更想知道哪几行有问题，改完再传一次，而不是传 200 行错一行全白费。这个选择放到正式业务里未必合适，取决于要不要保证原子性。
