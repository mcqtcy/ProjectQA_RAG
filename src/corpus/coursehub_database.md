# 数据库设计

14 张表，建表脚本在 [`sql/course_sys.sql`](https://github.com/mcqtcy/CourseHub/blob/main/sql/course_sys.sql)。按用途分四组：账号与权限（4 张）、教学业务（4 张）、审计日志（2 张）、选课审批与集成（4 张）。

## ER 图

```mermaid
erDiagram
    t_user ||--o{ t_user_menu : "授权"
    t_menu ||--o{ t_user_menu : "被授权"
    t_menu ||--o{ t_menu : "父子（pid）"
    t_teacher ||--o{ t_course : "开课"
    t_student ||--o{ t_sc : "选课"
    t_course ||--o{ t_sc : "被选"
    t_student ||--o{ t_enroll_apply : "提交申请"
    t_course ||--o{ t_enroll_apply : "被申请"
    t_enroll_apply ||--o{ t_approval_log : "审批记录"

    t_user {
        int id PK
        varchar username UK "唯一登录名（学号 / 教工号）"
        varchar password "BCrypt 密文（强度 10，盐内嵌 60 位）"
        int role "0 学生 1 管理员 2 教师"
        int ref_id "绑定学生 sid / 教师 tid"
    }

    t_menu {
        int id PK
        int pid "0 表示顶级"
        varchar name "菜单名"
        varchar url "请求路径，兼作权限标识"
    }

    t_user_menu {
        int uid PK "FK -> t_user.id"
        int mid PK "FK -> t_menu.id"
    }

    t_teacher {
        int tid PK
        varchar t_name
        char t_sex
        int t_age
        varchar t_phone
        varchar t_dept
    }

    t_student {
        int sid PK
        varchar s_name
        varchar s_gender
        varchar s_major
    }

    t_course {
        int cid PK
        varchar cname
        decimal credit
        int tid FK "FK -> t_teacher.tid"
    }

    t_sc {
        int sid PK "FK -> t_student.sid"
        int cid PK "FK -> t_course.cid"
        decimal score "无成绩时为 NULL"
    }

    t_log {
        int id PK
        varchar username
        varchar operation "业务语义描述"
        datetime create_time
        varchar method "类名.方法名"
        text params "入参快照"
    }

    t_access_log {
        int id PK
        varchar username
        varchar request_uri
        varchar request_method
        varchar ip
        datetime create_time
    }

    t_login_attempt {
        varchar username PK
        int fail_count
        datetime lock_until "连续失败 5 次锁定 10 分钟"
        datetime last_fail_at
    }

    t_biz_config {
        varchar conf_key PK
        varchar conf_value
        varchar conf_desc
        datetime update_time
    }

    t_enroll_apply {
        int id PK
        int sid "FK -> t_student.sid"
        int cid "FK -> t_course.cid"
        varchar status "DRAFT/PENDING/APPROVED/REJECTED/WITHDRAWN"
        varchar active_key UK "仅未终结状态生成 sid-cid"
        datetime create_time
        datetime finish_time
    }

    t_approval_log {
        int id PK
        int apply_id "FK -> t_enroll_apply.id"
        varchar action
        varchar from_status
        varchar to_status
        datetime create_time
    }

    t_integration_outbox {
        int id PK
        varchar event_id UK "幂等键"
        varchar event_type
        text payload
        varchar status "PENDING/SENT/DEAD"
        int retry_count
        datetime next_retry_time
        varchar claim_owner "多实例认领者"
        datetime lease_until "认领租约到期时间"
    }
```

## 各表说明

| 表 | 分组 | 干什么用 | 值得说一句的地方 |
|---|---|---|---|
| `t_user` | 账号权限 | 登录账号 | `username` 唯一（学号 / 教工号）；密码存 BCrypt 密文（强度 10，盐内嵌在 60 位密文里），库里不再单独存 `salt`；老库的加盐 MD5 账号登录成功后由 `UserRealm` 懒升级为 BCrypt |
| `t_menu` | 账号权限 | 菜单树，同时是权限表 | `pid` 自关联成树；`url` 既渲染菜单又当权限标识，一张表两用 |
| `t_user_menu` | 账号权限 | 谁被授权了哪些菜单 | 联合主键 `(uid, mid)`，同一条授权插不进第二次 |
| `t_teacher` | 教学业务 | 教师档案 | 被 `t_course.tid` 引用，删教师时 `SET NULL` |
| `t_student` | 教学业务 | 学生档案 | 被 `t_sc.sid` 引用，删学生时 `CASCADE` |
| `t_course` | 教学业务 | 课程 | `credit` 用 `DECIMAL(3,1)`，避开浮点误差 |
| `t_sc` | 教学业务 | 选课和成绩 | 联合主键 `(sid, cid)` 挡重复选课；`score` 允许 NULL 表示还没录 |
| `t_log` | 审计 | 操作日志 | AOP 切面写，带方法名和参数快照 |
| `t_access_log` | 审计 | 访问日志 | `AccessLogFilter` 写，请求级，带 IP 和 URI |
| `t_login_attempt` | 账号权限 | 登录失败计数与锁定 | `username` 为主键，`fail_count` / `lock_until` 落库，重启与多实例共享，连续失败 5 次锁定 10 分钟 |
| `t_biz_config` | 审批与集成 | 选课业务规则配置 | key-value 存 5 项规则，管理员改完下一次请求即生效，无需改代码或重启 |
| `t_enroll_apply` | 审批与集成 | 选课申请单 | 状态机 DRAFT→PENDING→APPROVED/REJECTED/WITHDRAWN；生成列 `active_key` + 唯一索引 `uk_apply_active` 保证同一学生同一课程同时只有一张待审单 |
| `t_approval_log` | 审批与集成 | 审批日志 | 记动作、前后状态、操作人与意见，按 `apply_id` 建索引 |
| `t_integration_outbox` | 审批与集成 | 集成 outbox | `event_id` 幂等键；`claim_owner` + `lease_until` 租约支持多实例安全领取，`next_retry_time` + `retry_count` 做指数退避，超限转 DEAD |

## 五处设计上的选择

**选课表用联合主键，没加自增 id**
`PRIMARY KEY (sid, cid)` 让"同一个学生选同一门课两次"在库层面就写不进去，业务代码不用再查一遍重。代价是插入冲突要接 `DuplicateKeyException`，再翻成页面上能看懂的提示。

**没建 `t_permission` 表，按钮级另用权限码补**
常见的做法是角色—权限—资源三张表。这个系统只有一套后台菜单，再拆一层就多一次 join，所以让 `t_menu.url` 直接当权限标识：有这条菜单，就有访问这个 URL 的权限。代价是菜单层只能到页面 / 接口；按钮级用 `ButtonPermissionCatalog` 的权限码（`course:delete`、`score:edit` 等）补上，同一套码既控模板按钮显隐（`perms` 注入），也由 `@RequiresPermissions` 在后端拦接口，不与菜单表重复建模。

**日志表不设外键**
`t_log` 和 `t_access_log` 里的 `username` 存的是字符串，不是 `uid`。原因是日志要在用户被删掉之后还能看，外键会把删用户和删日志绑在一起。多存一份字符串，换日志独立。

**删教师 `SET NULL`，删学生 `CASCADE`**
删掉教师不该连带删掉他开过的课，课程记录本身有用，所以 `t_course.tid` 设 `SET NULL`；删学生就该同时清掉他的选课和成绩，不然会留一堆孤儿数据。

## 索引

建表脚本里已经带上了业务查询需要的索引，不再只靠主键和唯一约束：

| 索引 | 表 | 服务于 |
|---|---|---|
| `idx_sc_cid (cid)` | `t_sc` | `/chart/courseEnroll` 按课程统计人数、课程列表人数列 |
| `idx_course_tid (tid)` | `t_course` | 教师维度筛课程 |
| `idx_log_time (create_time)` | `t_log` | 操作日志按时间倒序分页 |
| `idx_access_time (create_time)` | `t_access_log` | 访问日志按时间倒序分页 |
| `uk_apply_active (active_key)` | `t_enroll_apply` | 同一学生同一课程只能有一张待审单 |
| `idx_apply_sid (sid)` / `idx_apply_status (status)` | `t_enroll_apply` | 我的申请列表、按状态筛待审单 |
| `idx_log_apply (apply_id)` | `t_approval_log` | 审批日志按申请单查 |
| `idx_outbox_status (status, next_retry_time)` / `idx_outbox_claim (status, next_retry_time, lease_until)` | `t_integration_outbox` | 定时任务扫到期行、多实例 `FOR UPDATE SKIP LOCKED` 领取 |

唯一约束还有 `t_user.username`、`t_teacher.t_no`、`t_student.s_no`、`t_integration_outbox.event_id`。14 张表、万级数据的量级下，分页和图表统计都在毫秒级。
