# 贴吧日报 · 多源聚合爬虫

每天定时从多个数据源采集内容，AI 生成一段人话摘要，输出 **txt / 网页 / Excel** 三种形态，
连续失败自动推微信告警。

**不是教学 demo，是在一台 1.7G 内存的云服务器上跑了很久的生产脚本。**

> **在线预览**：<https://123.56.145.225/daily/>
> （用 IP 直连、自签证书，浏览器会报不安全警告，点「继续访问」即可。没有域名是因为
> 国内服务器用域名必须备案，而免费试用的 ECS 不满足备案要求 —— 这笔账我算过，不值得。）

![日报页面](docs/screenshot-daily.png)

最上面那条绿的是健康条：跑成功了没、上次是几点、几个源正常。
下面是 AI 摘要和各吧热帖。截图是真实运行结果，不是设计稿。

```
✓ 数据正常 · 更新于 2026-12-11 09:48:07 · 4/4

◆ 今天怎么样
今天大肥鱼吧里在晒表情包和晒家，热度最高那条是求分享最喜欢的表情包。
deepseek 那边有人突然被封号，还有人在聊下载 agent 和开源模型会不会被查户口。
阮一峰周刊更新到 423 期，讲密码学。

【大肥鱼吧 · 热帖日报】12-11
共 10 条
1.🔥 给吧友画头像，先到先得，画丑了别赖我
   1507回复 / 14488浏览 · 贴吧用户_JbR2SZ5
...
```

## 特性

| | |
|---|---|
| **多数据源** | 贴吧 / RSS(Atom) 两种实现，加源改一行 JSON，不用碰代码 |
| **AI 摘要** | 对比昨天数据只讲变化，禁套话，说不出来就说"没什么新的" |
| **失败自愈** | 每个源重试 3 次指数退避；容器崩溃自动重启 |
| **健康可见** | 网页顶部三色条（全成功绿 / 部分失败黄 / 全挂红） |
| **主动告警** | 连续失败 2 次、30 小时无产出、恢复正常，三种情况推微信 |
| **三形态交付** | txt 给人扫、网页给人看、xlsx 给人筛排序 |

## 快速开始

```bash
git clone git@github.com:963214785-bot/tieba-daily.git
cd tieba-daily

cp .env.example .env
vim .env                      # 填 BARS / NOTIFY / SUMMARY_API_KEY

cp sources.example.json sources.json
docker compose up -d
docker compose logs -f
```

跑起来之后：

```
data/latest.txt      最新一份日报
data/latest.xlsx     Excel 版（三个 sheet）
data/index.html      网页版
data/health.json     健康状态（给告警和看门狗用）
data/history/*.json  每天的历史条目（给"和昨天比"用）
```

## 加数据源 = 改一行配置

```json
[
  {"type": "tieba", "bar": "大肥鱼",  "top": 6},
  {"type": "rss",   "name": "阮一峰周刊",
   "url": "https://www.ruanyifeng.com/blog/atom.xml", "top": 3}
]
```

`docker compose restart` 生效，**连镜像都不用重建**。

加一种全新的源（比如某个 JSON API）：在 `sources.py` 里继承 `Source`、实现 `fetch()`
返回 `Item` 列表、注册进 `REGISTRY`。

## 数据层（SQLite）

之前每天的数据只活在一个 txt 和一个 xlsx 里，看完就没了。

问「这个话题是怎么火起来的」「哪个吧在涨」——**答不出来**，因为历史数据没有身份：
同一个帖子在不同天是两条孤立记录。

### 为什么是 SQLite 不是 Postgres

```
数据量：每天 40 条，一年 1.5 万条
写入者：一个，每天一次
宿主机：1.7G 内存，Postgres 要吃掉 150-250MB
```

**单机、单写、数据量小 → SQLite 是正确选择，不是妥协。**

等要做多机 / 多人实时查询时再换，那时数据模型也不用改。

### 表结构

```sql
source   数据源（name / kind）
run      每次抓取（跑了几轮、几个源成功）
item     条目 —— 核心表，按 (day, source_id, uid) 唯一
```

三个关键字段：

| 字段 | 作用 |
|---|---|
| `uid` | 帖子身份。有 tid 用 tid（`u:11270391874`），没有就用标题 hash |
| `first_seen` | 这个帖子在库里最早出现的日期 |
| `last_seen` | 最近一次被看到 |

**有了 uid，跨天的记录才能连成一条线。**

### 幂等

同一天重跑不会长出重复行 —— 热度会更新成最新值。
（贴吧数据是活的，一天内回复数在涨，重跑就该反映最新。）

实测：`重跑: 新增 0 条 / 更新 1 条`

### 能回答什么问题

```bash
# 每天多少条、在不在涨
python db.py stats --days 30

# 一个帖子跨天的热度曲线
python db.py trend --url https://tieba.baidu.com/p/11270391874

# 近 7 天涨得最猛的（这才是落库之后才有的能力）
python db.py rising --days 7

# 标题里搜关键词
python db.py search 大肥鱼

# 临时分析，直接写 SQL
python db.py sql "SELECT day, SUM(hot) FROM item GROUP BY day"
```

### 踩过的坑：涨幅不能取 MAX-MIN

第一版用 `MAX(hot) - MIN(hot)` 当涨幅，结果「50 → 45」这种**降的也被算成涨了 5**。

必须取**按天排序的首尾值**，不能用最大最小值 —— 那个分不清方向。

### 落库不影响日报

跟其他附属功能一个规矩：

```
[db] run #1 · 4 个源 · 新增 43 条 / 更新 0 条
```

落库挂了只写一行日志，日报、Excel、告警全部照常。

自测：`python test_db.py`（造两天数据，验证幂等/趋势/涨榜/挂源不写库）

## 架构

```
                 sources.json（配置驱动）
                        │
        ┌───────────────┴───────────────┐
   TiebaSource                      RssSource
   （客户端签名接口）                （RSS 2.0 / Atom）
        └───────────────┬───────────────┘
                        │  统一成 Item
                   daily.py
         ┌──────────────┼──────────────┬──────────┐
    history.json    data_blocks         │      db.py
         │              │               │    （SQLite）
  summarize.py      export.py           │       │
  （对比昨天）      （openpyxl）          │   trend/rising
         └──────────────┼───────────────┘
                        │
              txt / index.html / xlsx
                        │
                    loop.py
              ┌─────────┴─────────┐
          主循环               看门狗
        （每天 08:00）      （每 30 分钟查一次）
              └─────────┬─────────┘
                   notify.py
              （Server酱 / 群机器人 / 邮件）
```

## 工程细节：踩过的坑

**这一节是整个项目里最值钱的部分。** 每一条都是实际撞过、改过、又验证过的。

### 数据源相关

**1. 贴吧的 `thread_list` 在响应顶层，不在 `data.data` 里。**
网上教程大多写错。按错的路径取，永远拿到空列表，而且不报错——最难查的那种 bug。

**2. 贴吧客户端接口要签名。**
`sign = MD5(按 key 排序的 k=v 串 + 'tiebaclient!!!')` 转大写，
且 `client_type=2`、`client_version=12.34.0.1` **参与签名**，漏一个就 401。
网页版接口对普通请求一律返回 403「百度安全验证」，所以走客户端接口是对的。

**3. 不是所有 RSS 都能从云服务器拉到。**
V2EX 的 IPv4 解析到境外 CDN 段，从国内机房连 `Errno 101 Network is unreachable`。
**验证方法：把地址丢进容器里跑一次 `urlopen`，别在宿主机测**——两边网络环境不一样，
宿主机 curl 通不代表容器通。

### 容器相关

**4. `docker kill` 不触发 `restart: always`。**
这是设计如此——它只对**进程真崩溃**生效，手动 kill 被视为人工停止。
正确验证自愈的方法是：从宿主机 `kill -9 $(docker inspect -f '{{.State.Pid}}' 容器名)`。

**5. 容器里的 PID 1 会忽略从命名空间内部发来的信号。**
`docker exec 容器 kill -9 1` 什么都不会发生。必须从宿主机杀。

**6. 时区必须显式设。**
宿主设了 `Asia/Shanghai` 不代表容器继承。不设的话"每天 08:00"实际跑在 UTC 16:00。

### 缓存与成本

**7. 内容 hash 做缓存 key，在活数据上永远打不中。**
第一版用"标题集合的 md5"当 key，结果同一个小时内跑两次，
回复数在涨、新帖在冒，列表就不一样（885 字 → 893 字），hash 必变。
**改成按「日期 + 数据源」缓存**：同一天重跑多少次只调一次 API。
代价是当天数据更新后摘要不刷新——可接受，日报摘要本来就是"今天早上的印象"。

**8. 成本不是问题，废话才是。**
一次摘要输入 730 tok / 输出 74 tok，约 **0.0009 元**，一个月不到 3 分钱。
真正要防的是模型写"今日热度持续攀升"这种看了等于没看的车轱辘话。
所以提示词里明确禁了「持续攀升 / 引发讨论 / 值得关注 / 反映出」，并要求
**没变化就直说"今天没什么新的"，不要凑字数**。

### 交付质量

**9. Excel 里的数字必须写成 `int`，不能是字符串。**
否则用户在 Excel 里点排序，`"9"` 会排在 `"113"` 后面。
看起来没毛病，一排序就露馅。

**10. 链接要是真超链接**（`cell.hyperlink`），不能只填文本。
数据行还要 `freeze_panes` 冻结表头、`auto_filter` 开筛选——打开就能用。

### 可运维性

**11. 每一层降级都要写，而且都要实测。**
现在的验证矩阵：

| 情况 | 行为 |
|---|---|
| 没配 API key | `[ai] 跳过`，日报照出 |
| key 填错 | `[ai] 失败（不影响日报）：HTTPError 401`，日报照出 |
| openpyxl 没装 | 跳过 xlsx，txt 和网页照出 |
| 告警发送失败 | 只写日志，不抛异常 |
| 一个源挂了 | 其余源照出，网页标黄 |
| 全部源挂了 | 网页标红 + 连续失败计数 + 触发告警 |

**核心原则：附属功能（摘要/Excel/告警）永远不能让主流程（抓取）挂掉。**
日报 95% 的价值在数据本身。

**12. 告警要限流。**
同一类问题 6 小时内不重复发，否则一个坏掉的源能把微信刷屏。
但**恢复必须单独发一条**——不然你不知道它是好了还是死了。

## 配置

全部走环境变量，见 `.env.example`。

```bash
BARS=大肥鱼,deepseek        # 没有 sources.json 时退回这个
SOURCES_FILE=/app/sources.json
RUN_AT=08:00
RETRIES=3
BACKOFF=1.0

NOTIFY=none                 # none / serverchan / webhook / email
SERVERCHAN_KEY=
WEBHOOK_URL=                # 企微/钉钉/飞书，格式自动识别
SMTP_USER= smtp.qq.com ...

SUMMARY=auto                # auto / on / off
SUMMARY_API_KEY=
SUMMARY_API_URL=https://api.deepseek.com/chat/completions
SUMMARY_MODEL=deepseek-chat

ALERT_AFTER=2               # 连续失败几次才告警
STALE_HOURS=30              # 多久没产出算异常
```

`SUMMARY_API_URL` 是标准 OpenAI 兼容端点，**任何兼容接口都能换**。

## 依赖

抓取、通知、调度全部标准库。只有两处外部依赖：

```
openpyxl      导出 Excel
DeepSeek API  AI 摘要（可关）
```

## 合规声明

本项目只处理**公开可访问**的内容，用于信息聚合与趋势观察。

**不做也不接**：
- 采集个人信息、私信、需要登录态才能看的内容
- 高频请求（源之间强制间隔 1.5s）
- 绕过付费墙、验证码、风控
- 转售平台核心数据

使用者需自行遵守目标站点的 robots.txt 与服务条款。

## License

MIT
