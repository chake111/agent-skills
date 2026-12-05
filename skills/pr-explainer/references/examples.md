# PR 讲解与审阅参考样例

样例 0–4 提炼自真实 PR 讲解与审阅记录；样例 5–8 为虚构**示意样例**，仅用于校准结构、密度与语气。

| 样例 | 内容 | 对应模式 / 分档 |
| --- | --- | --- |
| 0 | 「说说进度」高密快报（`<= 350` 字，零代码块） | 进度快报 |
| 1 | 黑话反例 / 冗长低密反例 / 半截坑反例 vs 高密正例（总表 + 单 `diff` 块） | A1 |
| 2 | 用户要求「不展示代码」时的纯业务场景写法 | A2 |
| 3 | 大 PR 四层人工审阅分诊 | B |
| 4 | 单点文件核查；概念对比 | C、D |
| 5 | 缺陷修复 PR（TypeScript，示意） | A3 |
| 6 | 新功能 PR（Python，示意） | A4 |
| 7 | 「简单说说」的浓缩版（`<= 200` 字） | 极简总览 |
| 8 | 四类追问：细说 / 前提纠偏 / 安全吗 / 工程思想 | D |

---

## 样例 0：「说说进度」高密快报（`<= 350` 字，零代码块）

用户：「PR #36 /pr-explainer 说说进度」

> **状态**：PR #36（`stage/pr-5a`，7 commits）6 项 CI 全绿，`mergeable: true` 待审合入。10 阶段路线已完成阶段 0.5 + 后端 5 阶段，合入后仅剩前端 `PR 5B`/`5C`（本地已过 L2/L3 与 32 张截图）。
>
> **本 PR 改动**（90 文件，扣除 lockfile 与生成的 `schema.d.ts` 后聚焦前端非 `.vue` 层；后端、表结构与 58 个 `.vue` 逻辑不变）：
>
> | 改动 | 旧坑后果 → 改法与兜底 |
> | --- | --- |
> | 测试下沉 | 4 个单测靠正则+`new Function` 跑 `.vue`（加 TS 即报错）→ 逻辑抽成 5 个纯 `.ts`，Node 22 直跑 |
> | 24 个 `.js→.ts` | 手拼 URL/返参无类型（改字段联调才拿 `undefined`）→ `openapi.json` 生成 `schema.d.ts` 推导类型，WS 加 `isServerFrame`，`api:check`+`vue-tsc` 兜底 |
> | 跨端解耦 | `ConsultPanel` 直导双端 API（客户端耦合管理端模块）→ `fetchMessages` prop 注入 + `@/api/common`，ESLint 锁目录禁导 |
> | CI 修复 | `node:22.18` `EBADENGINE` 与 5 处注释漂移 → Dockerfile 升 `node:22-alpine` 对齐后全绿 |
>
> **下一步**：可直接 Approve & Merge；如需复核重点文件，回复「怎么审 PR #36」。

---

## 样例 1：反例（黑话 / 冗长低密 / 半截坑）vs 高密正例（A1）

### 反例 A（黑话墙）

> **背景**：持久化模型直接暴露为接口契约，依赖反射进行隐式映射转换，缺少不可变视图对象与具名结构化投影，导致字段演进时存在隐式数据泄露与契约漂移风险。

问题：逼着懂代码的读者二次破译抽象译名。

### 反例 B（可读但冗长、低密度）

- 总括里把 4 件事全讲一遍，下面 4 个 `####` 章节每节又重复 `背景 / 旧写法怎么踩坑` + 两个独立 fenced 代码块（改前一个、改后一个）+ `收益、防回退与代价` + `---` 分割线，连「改两行 import」也贴 12 行代码，1,500 字只装了 4 个事实。

### 反例 C（半截坑：只写触发或「线上才炸 / 编译期无感」，没写坏成什么样）

> - `fetchMessages` 只写 `type: Function`，换错分页入参或返参签名**线上才炸**；`PetPicker` 传错 `modelValue` 类型**编译期无感**；取消弹窗 `.catch(() => ({}))` **混同「点取消」与缺字段**。

问题：停在「线上才炸 / 编译期无感 / 混同 A 与 B」，读者仍看不到旧代码在运行期具体会坏成什么样；且大批量加类型 PR 若只按改动行数挑最大文件，容易漏掉中小型 diff 里的真实运行时守卫修复。对比写全「触发 → 可观测坏结果」（并区分既有运行时缺陷与潜在演进隐患）：

> - **既有运行时缺陷**：`PaymentTicket.vue` 支付失败回查后直接读 `cause.code`，`catch` 到非标准异常会二次抛 `TypeError` 掉进外层兜底，把明确的业务拒绝原因误盖成「暂时无法确认支付结果」；`Booking.vue` 写 `Number(route.query.scheduleId)`，链接带重复参数 `?scheduleId=1&scheduleId=2`（解析为数组）会算出 `NaN`，预约页静默选中失效时段。
> - **潜在演进隐患**：`PetForm.vue` 用 `Object.fromEntries` 动态拼提交体，后端改字段名时编译照过，用户点保存后新填值会被后端静默忽略或线上弹 400。

### 正例（高密 A1：定调 + 紧凑总表 + 1 处单 `diff` 块 + 1 条 ASCII 链路）

> **一句话定调**：把「反射拷贝静默丢字段/泄隐私」和「前后端字段靠人脑同步」前移到编译期；共改 42 文件（未逐行读自动生成的 `openapi.json`），**实际返回 JSON 与数据库表不变**。
>
> | 改动点 | 旧写法会坏成什么样（触发 → 后果） | 改法、防回退与代价 |
> | --- | --- | --- |
> | 28 个 `VO` 转 `record` | `BeanUtils.copyProperties` 按同名反射拷贝，实体字段改名（如 `title → jobTitle`）编译照过但线上返回 `null`，新增 `phone` 还会误泄 | 全改显式全参构造 + `ArchUnit` 禁用 `BeanUtils`；代价是增删字段需手改 1 处构造 |
> | 离线 OpenAPI 导出 | 后端改 DTO 字段后前端不报错，联调点到页面才拿 `undefined` | 单测导出 `openapi.json` + 集成测试逐字节核对；代价是改接口需多跑一步刷快照 |
>
> 关键对照（仅展最核心两处）：
> ```diff
> - DoctorCardVO vo = new DoctorCardVO();
> - BeanUtils.copyProperties(doctor, vo);   // 改名静默返回 null，同名内部字段误透传
> + return new DoctorCardVO(doctor.getId(), doctor.getName(), doctor.getTitle()); // 少传/改名编译期报错
> ```
> ```text
> 旧：改后端 DTO ──(人脑记忆)──▶ 手改前端 API ──▶ 联调爆字段不一致
> 新：后端 DTO ──▶ 离线单测生成 openapi.json ──(集成测试校验)──▶ 自动生成前端类型
> ```
>
> **边界**：本 PR 刻意不动前端调用点（留给下游前端 PR 消费新快照）；如需按风险分层审阅，回复「怎么审这个 PR」。

---

## 样例 2：用户显式要求「不展示代码」时的纯业务场景写法（A2）

> **定调**：只整理后端状态值与后台权限声明，不改页面交互和数据库表（共 38 文件）。
> 1. **数字状态收拢成固定清单**：以前「预约已完成」和「支付已退款」都用数字 `2`，传串了系统查不出，线上会把已退款错当成已完成；现改为带语义的固定枚举，传错打包前直接拦截。
> 2. **后台接口改为默认拒绝、显式标权**：以前管理员和医生共用后台登录，漏写一行权限校验就会导致医生越权；现由架构规则强制每个后台接口明示允许角色，漏标无法合并。

---

## 样例 3：大 PR 四层人工审阅分诊（模式 B）

> 按 **出错后果半径 × 机器能否兜底** 分四层，只需精读第 1、2 层（GitHub Files changed 页顶部可用 `Filter changed files...` 直搜文件名）：
>
> | 层级 | 文件与数量 | 人工动作 |
> | --- | --- | --- |
> | **第 1 层：信任根与不可逆边界** | 3 个：`workflow.yml`、`verify-actor.mjs`、`V12__add_status.sql` | 逐行精读（重点见下） |
> | **第 2 层：运行时业务逻辑** | 2 个：`OrderService.java`、**上调** `OrderServiceTest.java` | 只核不变量与被删断言 |
> | **第 3 层：规则与配置口径** | 1 个：`budget.json` | 抽检上限与过期策略 |
> | **第 4 层：机械改动与日志** | 其余 64 个格式化/报告文件 | 折叠跳过（已核对 `gh pr checks` K 项 CI 全过且覆盖对应模块） |
>
> **第 1、2 层核对清单**：
> - `path/to/workflow.yml`：核对触发事件、最小 `permissions`、`checkout ref` 是否锁主干、是否执行 PR 分支代码。
> - `path/to/verify-actor.mjs`：核对标签豁免是否查真实操作人且限定核心维护者。
> - `path/to/V12__add_status.sql`：核对是否可回滚、是否锁大表。
> - `path/to/OrderService.java`：核对幂等键冲突与空值分支语义未变。
> - `path/to/OrderServiceTest.java`（从第 4 层上调）：删了 3 处 `assertEquals`，需确认对应行为仍有其他断言兜底。

---

## 样例 4：单点文件核查与概念对比（模式 C、D）

### 单点文件核查（模式 C）

> 已读取 PR head 的 `verify-actor.mjs` 并核对全部调用点：
> - **已核实**：① 调 API 查实际贴标人权限而非提交邮箱（L31–44）；② 失效时间与 `head_sha` 绑定（L52–60）；③ 安全阻断不可被标签绕过（L70–78）。
> - **非阻断边界局限**：时间窗用了 `committer.date`（L47，客户端可伪造，非服务端接收时间）。
>   - **前提与影响**：触发需先具备贴标权限；workflow 的 `if:` 限维护者角色，但**我未核对仓库 Settings 实际权限列表**（请确认）。若前提成立不构成外部越权，按已核对范围未发现阻断项；若后续加外部协作者建议改服务端事件时间。

### 概念解释（模式 D）

> **`record`** 是 Java 16+ 的不可变数据载体语法，本 PR 中 `dto/*VO.java` 均改为 `record`。
>
> | 维度 | 普通 `class` | `record` |
> | --- | --- | --- |
> | 样板与可变性 | 需手写或靠 Lombok，字段默认可变 | 编译器生成全参构造/getter/`equals`，字段全 `final` |
> | 构造校验 | 易漏传字段留 `null` | 少传字段直接编译报错 |
>
> **不适用场景**：需要无参构造 + setter 回填的 ORM `Entity`；需要类继承（`record` 隐式 `final`）；十几个可选字段且需 Builder 的配置类。

---

## 样例 5：缺陷修复 PR（A3，示意）

> **定调**：修「订单取消后优惠券未退回」，只改 `cancelOrder` 与 1 个测试，不动表结构和接口。
> - **触发症状**（PR 描述）：客服收到多起「取消订单但券仍显示已使用」反馈。
> - **根因与修复**：取消与退券分两步执行，退券抛错被 `catch` 吞掉，导致订单已落库取消但券没退。
>   ```diff
>   - await orderRepo.markCancelled(order.id)
>   - try { await couponRepo.release(order.couponId) } catch (e) { logger.warn(e) }
>   + await db.transaction(async (tx) => {
>   +   await tx.orders.markCancelled(order.id)
>   +   await tx.coupons.release(order.couponId)
>   + })
>   ```
> - **防复发与未覆盖**：新增测试模拟退券抛错断言订单保持 `PAID`；历史已出错订单**未补数据**（无迁移脚本）。仅读 diff 未跑测试，未看 CI 日志。

---

## 样例 6：新功能 PR（A4，示意）

> **定调**：新增异步「导出订单 CSV」（`GET /orders/export` + 后台任务），不动订单表；6 文件（4 新增）。
> - **入口与流程**（PR 描述称以前靠手工跑 SQL）：接口鉴权复用 `require_ops`，立即返回 `job_id` 供轮询；后台 `run_export` 按 1000 行游标分页写临时 CSV 后传对象存储（推断为防大结果集 OOM，PR 描述未说明）：
>   ```python
>   @router.get("/orders/export")
>   def start_export(filters: OrderFilter, user=Depends(require_ops)):
>       return {"job_id": export_queue.enqueue(run_export, filters, user.id).id}
>   ```
> - **影响面与测试边界**：仅在 `routers/__init__.py` 加 1 行路由，复用未改动的 `OrderRepo.iter_by_filter`。新增 2 个单测（空结果、过滤），**未测超大结果集与中途失败**；定时导出与邮件通知留待后续 PR。

---

## 样例 7：「简单说说」浓缩版（`<= 200` 字）

> 这个 PR 把订单取消里的「改状态」和「退券」收进同一事务，修掉退券失败被吞导致券不退的问题；只改 1 个函数和 1 个测试，不动表和接口。
> - 根因：退券异常被 `catch` 吞掉，订单已落库取消。
> - 兜底：补了退券抛错时订单状态回滚的测试。
> - 边界：历史上已出错的订单没补数据。
>
> 如需看代码 diff 或验证细节直接说。

---

## 样例 8：四类追问（模式 D，示意）

### 8a. 「细说『把循环依赖拆成单向』」
> 1. **为何成环**：`billing` 结算读 `orders` 状态，`orders` 取消又调 `billing` 退款，双向 import 互相牵连。
> 2. **怎么拆**：抽只放接口和事件的 `contracts` 包，改为 `orders → contracts ← billing`（取消发 `OrderCancelled` 事件，不再 import `billing`）。
> 3. **为何不留豁免清单**：豁免表只会越积越长；本 PR 一次清零并加依赖方向门禁，防回流。

### 8b. 错误前提纠偏（「是不是把测试改松了才绿的？」）
> 不是。测试文件只有新增，无删改旧断言（`git diff --stat` 显示测试 +46 −0）：只在 `OrderServiceTest` 末尾加 2 个用例，无 `skip`/`@Disabled`。未核对项：未看 CI 原始日志，仅见状态为 passed。

### 8c. 「安全吗 / 能回滚吗」
> 按已核对范围未发现阻断项，是否合并由你决定。
> - **影响半径**：仅取消订单路径；事务范围变大后耗时可能略增（无压测数据）。
> - **回滚**：无 DDL 迁移与接口变更，可直接 revert（退回旧逻辑）。
> - **未验证项**：未跑测试与 CI 日志；并发取消隔离级别影响 diff 未体现，需找作者确认。

### 8d. 「背后的工程思想 / 为什么之前那样做不好」
> 以下按 diff 提炼 2 条工程原则（属事后工程解读，PR 描述未点名）：
>
> 1. **让非法状态写不出来（Make Illegal States Unrepresentable）** — 对应把 `Result<T>` 拆成非空 `Result<T>`、`OptionalResult<T>`、`EmptyResult`。旧写法里「真 bug 漏查返回 `null`」与「合法允许为空（如未开发票）」长得一样，前端要么到处 `if (!res.data)` 吞掉真 bug，要么漏判崩页；拆三态后非空查询误传 `null` 在构造期即炸。代价：多 2 个信封类、写接口须先声明可空性（小脚本不值得）。
> 2. **边界宽容解析，核心只碰强类型（Parse, Don't Validate）** — 对应 `ChatSocketHandler.parseInbound` 先用 `JsonNode` 保住 `requestId` 再转强类型帧。透传裸 `Map` 会让业务层到处判空强转；走另一极端直接硬反序列化，缺字段时会没读到 `requestId` 就跳 `catch`，回推 `ERROR` 丢追踪号致前端转圈超时。代价：入口多一层手写预解析（仅对外弱控协议入口值得）。
>
> 合起来看，核心转向是把靠人脑记和运行期踩坑的隐性约定，前移到编译期和协议边界层。
