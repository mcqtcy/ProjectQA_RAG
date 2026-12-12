# 数据库设计

9 张表，建表脚本在 [`sql/course_sys.sql`](../sql/course_sys.sql)。按用途分三组：账号与权限（3 张）、教学业务（4 张）、审计日志（2 张）。

## ER 图

```mermaid
erDiagram
    t_user ||--o{ t_user_menu : "授权"
    t_menu ||--o{ t_user_menu : "被授权"
    t_menu ||--o{ t_menu : "父子（pid）"
    t_teacher ||--o{ t_course : "开课"
    t_student ||--o{ t_sc : "选课"
    t_course ||--o{ t_sc : "被选"

    t_user {
        int id PK
        varchar username UK "唯一登录名"
        varchar password "加盐 MD5"
        varchar salt "每用户独立盐值"
        int role "0 普通 1 管理员"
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
```

## 各表说明

| 表 | 分组 | 干什么用 | 值得说一句的地方 |
|---|---|---|---|
| `t_user` | 账号权限 | 登录账号 | `username` 唯一；密码存 `MD5(明文 + salt)`，盐在库里另存一列 |
| `t_menu` | 账号权限 | 菜单树，同时是权限表 | `pid` 自关联成树；`url` 既渲染菜单又当权限标识，一张表两用 |
| `t_user_menu` | 账号权限 | 谁被授权了哪些菜单 | 联合主键 `(uid, mid)`，同一条授权插不进第二次 |
| `t_teacher` | 教学业务 | 教师档案 | 被 `t_course.tid` 引用，删教师时 `SET NULL` |
| `t_student` | 教学业务 | 学生档案 | 被 `t_sc.sid` 引用，删学生时 `CASCADE` |
| `t_course` | 教学业务 | 课程 | `credit` 用 `DECIMAL(3,1)`，避开浮点误差 |
| `t_sc` | 教学业务 | 选课和成绩 | 联合主键 `(sid, cid)` 挡重复选课；`score` 允许 NULL 表示还没录 |
| `t_log` | 审计 | 操作日志 | AOP 切面写，带方法名和参数快照 |
| `t_access_log` | 审计 | 访问日志 | `AccessLogFilter` 写，请求级，带 IP 和 URI |

## 四处设计上的选择

**选课表用联合主键，没加自增 id**
`PRIMARY KEY (sid, cid)` 让"同一个学生选同一门课两次"在库层面就写不进去，业务代码不用再查一遍重。代价是插入冲突要接 `DuplicateKeyException`，再翻成页面上能看懂的提示。

**没建 `t_permission` 表**
常见的做法是角色—权限—资源三张表。这个系统只有一套后台菜单，再拆一层就多一次 join，所以让 `t_menu.url` 直接当权限标识：有这条菜单，就有访问这个 URL 的权限。代价是粒度只能到页面 / 接口，按钮级做不了；真要做按钮权限，这一层得重来。

**日志表不设外键**
`t_log` 和 `t_access_log` 里的 `username` 存的是字符串，不是 `uid`。原因是日志要在用户被删掉之后还能看，外键会把删用户和删日志绑在一起。多存一份字符串，换日志独立。

**删教师 `SET NULL`，删学生 `CASCADE`**
删掉教师不该连带删掉他开过的课，课程记录本身有用，所以 `t_course.tid` 设 `SET NULL`；删学生就该同时清掉他的选课和成绩，不然会留一堆孤儿数据。

## 索引

现在只靠主键和 `t_user.username` 的唯一约束，没另建索引。9 张表、万级数据的量级下，分页和图表统计都在毫秒级。

如果数据涨到十万级，优先补两个：`t_sc(cid)`（`/chart/courseEnroll` 按课程统计人数现在会全表扫）和 `t_log(create_time)`（日志列表按时间倒序分页）。
