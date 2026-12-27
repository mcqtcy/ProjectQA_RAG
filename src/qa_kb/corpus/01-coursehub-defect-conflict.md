# CourseHub 选课时间冲突校验失效缺陷（D-2026-1217-01）

## 缺陷概览

缺陷编号：D-2026-1217-01。标题：选课时间冲突校验恒不生效，冲突课程可被成功选上。发现方式：新增 Playwright UI 用例 `test_student_enroll_conflict_and_drop_flow`。模块：我的选课 / `ScoreServiceImpl.enroll` / `ScoreMapper.findSelectedCourses`。严重级别：高。状态：已修复并回归通过。

## 复现步骤与现象

学生账号 20240001 登录，进入 `/sc/myCourses`。先选课程 9 机器学习导论（周五 1-2 节）成功，再选课程 15 线性代数（同为周五 1-2 节）。预期后端返回 code=409 并弹出“选课时间冲突”，实际课程 15 也被成功选上。UI 用例最初表现为选课后“已选课程（5 门）”断言失败，页面仍是 4 门；接口直调时又出现“与 Java 程序设计冲突”的错误提示，而 Java 程序设计是周一 1-2 节，不应冲突。

## 根因分析

根因有两层。第一层：`ScoreMapper.xml` 的 `findSelectedCourses` 查询只查了 cid、cname、credit、tid、tname、score，漏查 `day_of_week`、`start_section`、`end_section` 三列，导致 MyBatis 返回的已选 Course 时间字段为 null，`Course.hasTimeConflict` 直接返回 false，冲突校验恒不生效。第二层：测试库 15 门课的星期与节次曾被统一改成 1/1/2，与 `sql/course_sys.sql` 种子数据不一致，掩盖了不同课程的时间差异。

## 修复方案与回归

修复：`ScoreMapper.findSelectedCourses` 的 SELECT 增加 `c.day_of_week, c.start_section, c.end_section`；按 `sql/course_sys.sql` 恢复 15 门课的星期/节次种子值（例如 cid 9 与 cid 15 均为周五 1-2 节，Java 程序设计为周一 1-2 节）；清理测试残留选课记录恢复 sid=1 基线 4 门（cid 1/5/6/7）。回归：修复后选课时间冲突稳定返回 code=409；JUnit 5 78/78 通过，Playwright UI 9/9 通过，接口自动化 38 条套件中的冲突与并发用例通过；新增并发用例验证同一学生并发选课的数据一致性（含两门冲突课程并发只成功一门）。

## 测试启示

这个缺陷说明只测纯函数 `Course.hasTimeConflict` 不够，必须通过接口/UI 做集成验证，检查 MyBatis 映射后的字段是否完整。缺陷记录按六要素沉淀：标题、环境版本、复现步骤、预期与实际、严重级别、根因与修复回归。
