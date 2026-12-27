# CourseHub 三层测试资产与运行方式

## 测试分层与数量

CourseHub 共三层自动化测试：JUnit 5 单元测试 78 条（15 个测试类：MD5UtilTest 9、UserServiceImplTest 10、MenuAuthorizationFilterTest 5、MenuAuthorizationFilterEnrollAccessTest 5、CourseTimeConflictTest 5、CourseControllerEnrollmentTest 3、EnrollPolicyTest 8、EnrollApplyStateMachineTest 5、IntegrationSignerTest 6、OutboxPolicyTest 7、PasswordUtilTest 3、ButtonPermissionCatalogTest 3、OutboxClaimServiceTest 3、OutboxDispatcherTest 4、CourseOwnershipGuardTest 2）；pytest + requests 接口自动化 38 条（原 13 条 + 选课审批 10 条 + 安全与权限 14 条 + 容量防超卖 1 条）；Playwright + pytest UI 自动化 9 条。三层合计 125 条，形成单元、接口、UI 的金字塔结构。

## 环境与隔离

接口与 UI 测试使用独立 8081 测试实例，启动参数 `--server.port=8081 --coursehub.captcha.enabled=false` 或环境变量 `CAPTCHA_ENABLED=false`，默认配置仍开启验证码。8080 日常实例不用于跑选课/UI 测试。学生测试账号 20240001，初始密码 123456；教师账号 T2024001；依赖种子数据库 `sql/course_sys.sql`。

## 测试数据清理

每个接口和 UI 用例执行前后都会清理无成绩测试课程 cid 9 与 cid 15：调用 `/sc/drop?cid=9` 与 `/sc/drop?cid=15`，UI 用例在 finally 中清理。基线是学生已选 4 门有成绩课程（cid 1/5/6/7），因此测试可重复执行且不污染数据。Playwright UI 测试失败时自动截图到 `tests/ui/test-results/`，Windows 默认使用系统 Edge 通道 msedge，Linux/CI 使用自带 Chromium。

## 接口自动化重点用例

认证：未登录访问 `/sc/myCourses` 重定向 `/login`；未知账号登录失败；学生登录访问 `/home`。权限：学生访问 `/student/list`、`/teacher/list`、`/sc/add`、`/log/operationList` 均 403；学生调用 `/sc/batchInput` 被权限过滤器拦截 403；教师录入非本人课程 403 越权拦截。选课业务：cid 9 选课成功变为 5 门；cid 15 返回 code=409 时间冲突；退课恢复 4 门；重复选课、课程不存在、已有成绩不可退返回统一业务错误；教师成绩搜索与批量录入越界分数校验。容量与审批：10 个学生并发抢 3 个名额恰好 3 成功、7 个返回 409；审批流覆盖提交、撤回、通过、驳回与越权拦截；安全用例 14 条覆盖安全响应头、Cookie 属性、越权与注入探针。

## UI 自动化重点用例

9 条 UI 用例覆盖：登录页空值与验证码校验、未知账号登录失败、学生登录首页身份、我的选课与成绩单 GPA/排名、选课冲突与退课完整流程、学生访问管理页越权提示 403、教师成绩搜索、修改密码校验、管理员操作日志页。用例清单与测试计划、缺陷记录、测试报告存放在 `docs/testing/` 目录，接口说明在 `docs/api/auth-and-enrollment.md`。
