# CourseHub 选课事务与并发一致性设计

## 后端技术栈与事务边界

CourseHub 使用 Spring Boot 3.2、Spring MVC、MyBatis、MySQL、Druid 连接池、Shiro 与 Thymeleaf。学生选课 `ScoreServiceImpl.enroll` 与退课 `drop` 都标注 `@Transactional`，保证查重、时间冲突检测与写入在同一事务内完成。选课接口对外始终返回 HTTP 200，业务结果看 JSON 的 code：成功 200，时间冲突 409，其他失败 500。

## 并发问题与修复

同一学生并发选课用 `lockStudentForUpdate` 执行 `select ... for update` 锁定学生行，`t_sc` 联合主键 `(sid,cid)` 加捕获 `DuplicateKeyException` 兜底，保证同一学生只有一个请求成功、不会绕过冲突检查。

只靠先查后插在并发下有两个风险：同一学生同时提交两门时间冲突的课程，可能都在各自事务里通过冲突检查；同一门课并发重复提交可能触发数据库主键冲突异常，暴露 500 错误页。修复方案：一是在 `ScoreMapper` 增加 `lockStudentForUpdate`，执行 `select sid from t_student where sid = #{sid} for update` 锁定学生行，让同一学生的选课与退课串行执行，不同学生互不阻塞；二是在 `enroll` 捕获 `DuplicateKeyException`，结合 `t_sc` 联合主键 `(sid, cid)` 兜底，把并发重复提交转成统一的业务失败 JSON（code=500），不再返回异常页；2026-12-22 又补上 `t_course.capacity` 与课程行锁，在锁内读最新已选人数防止超卖。修复后同一学生并发选课时能够保证只有一个请求成功，不会绕过冲突检查。

## 并发测试用例

接口自动化新增两条并发用例。第一条 API-11：5 个线程通过 Barrier 同时 POST `/sc/enroll?cid=9`，断言全部 HTTP 200 且返回 JSON，恰好 1 个 code=200，其余 code=500，最终我的选课为 5 门. 第二条 API-12：学生并发选两门冲突课程怎么测试？用 2 个线程分别同时选 cid 9 与 cid 15（两门课时间冲突），断言结果恰好一个 code=200、一个 code=409，最终只多 1 门课。清理 cid 9 与 cid 15 后学生恢复 4 门基线。第三条容量防超卖用例：10 个学生并发抢 3 个名额，断言恰好 3 个成功、7 个返回 409，第 4 人继续请求仍被拒绝。

## 边界与后续

当前 MySQL 默认隔离级别下通过学生行锁保证同一学生串行选课；Mapper 查询在锁等待后读取最新已提交数据，从而看到另一事务的选课结果。未接入 Redis 分布式锁，因为单机事务配合行锁已满足课程项目规模；课程容量与防超卖已于 2026-12-22 补上（默认容量 50，锁学生行后再锁课程行，锁内读最新人数判断）；仍未实现候补队列与抢课限流。
