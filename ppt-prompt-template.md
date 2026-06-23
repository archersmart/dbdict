# PPT 生成提示词

请根据以下内容，生成一份专业的技术分享 PPT，风格简洁现代，面向技术团队。

---

## 幻灯片 1：封面

**标题：dbdict — 通用数据库数据字典工具**
**副标题：一个命令，掌握所有数据库结构**
**版本：v1.0.0**

---

## 幻灯片 2：痛点与背景

**标题：我们面对的问题**

- 企业 ERP 系统动辄 6000+ 张表，靠翻数据库或文档极低效
- 典型问题难以快速回答：
  - "物料相关的表在哪？"
  - "FNUMBER 字段出现在哪些表？"
  - "这些表之间是什么关系？"
- 数据源多样：MySQL、PostgreSQL、SQLite、PowerDesigner PDM 文件
- 现有工具只支持单一来源，无法统一检索

---

## 幻灯片 3：dbdict 是什么

**标题：dbdict — 一句话介绍**

将任意数据库的元数据采集到 SQLite，支持多维度查询、中文模糊搜索和 AI 问答。

**核心价值：**
- 🔌 **多源统一**：MySQL / PostgreSQL / SQLite / PDM → 一个 SQLite
- 🔍 **多维查询**：关键词、表名、字段名、外键关系
- 🤖 **AI 问答**：自然语言提问，自动检索 + LLM 回答
- 📋 **零依赖核心**：纯 Python 标准库，开箱即用

---

## 幻灯片 4：架构设计

**标题：分层架构 — 采集与查询解耦**

[架构图，用图示呈现]

```
         ┌─────────────────────────────────────┐
         │          CLI 入口 (__main__.py)       │
         │   collect │ query │ ask 三个子命令     │
         └──────────────┬──────────────────────┘
                        │
         ┌──────────────┴──────────────────────┐
         │         查询层 (query.py)            │
         │    统一查询，与数据源完全无关           │
         └──────────────┬──────────────────────┘
                        │ 读写
         ┌──────────────┴──────────────────────┐
         │    SQLite 数据字典 (统一 Schema)      │
         │  data_sources / tables / columns     │
         │  table_keys / indexes / relations    │
         │  search_index                        │
         └──────────────┬──────────────────────┘
                        │ 写入
    ┌────────┬──────────┼──────────┬──────────┐
    │        │          │          │          │
┌───┴───┐┌───┴───┐┌────┴───┐┌────┴───┐┌─────┴────┐
│  PDM  ││ MySQL ││  PG    ││ SQLite ││  AI 问答  │
│Collector││Collector││Collector││Collector││  (ask)   │
└───────┘└───────┘└────────┘└────────┘└──────────┘
```

**设计原则：** 采集层每种数据源一个 Collector，查询层只依赖 SQLite Schema，与数据源完全无关。

---

## 幻灯片 5：核心模块 — 采集器

**标题：采集器设计 — 策略模式 + 懒加载**

- **BaseCollector** 抽象基类定义统一接口：
  - `collect(conn)` → 采集元数据并写入 SQLite
  - `test_connection()` → 测试数据源连通性
  - `_insert_data_source()` / `_delete_existing()` → 增量同步支持

| 采集器 | 数据源 | 查询方式 | 核心系统表/视图 |
|--------|--------|----------|----------------|
| PdmCollector | PowerDesigner PDM | XML 解析 | 私有 XML 格式 |
| MySQLCollector | MySQL | INFORMATION_SCHEMA | TABLES, COLUMNS, STATISTICS, KEY_COLUMN_USAGE |
| PostgreSQLCollector | PostgreSQL | information_schema + pg_catalog | pg_class, pg_attribute, pg_constraint, pg_index |
| SQLiteCollector | SQLite | PRAGMA | table_info, index_list, foreign_key_list |

**懒加载策略：** pymysql / psycopg2 / httpx 仅在用户选择对应功能时 import，未安装则给出友好提示。

---

## 幻灯片 6：统一 Schema

**标题：7 张核心表，覆盖完整元数据**

[用表格或实体关系图呈现]

| 表名 | 作用 | 关键字段 |
|------|------|---------|
| data_sources | 数据来源 | source_type, source_name, connection_info, collected_at |
| tables | 表 | source_id, table_code, table_name, comment |
| columns | 字段 | table_id, column_code, data_type, nullable, is_primary_key, is_foreign_key |
| table_keys | 键/约束 | table_id, key_code, is_primary_key |
| key_columns | 键字段关联 | key_id, column_id, ordinal |
| indexes | 索引 | table_id, index_name, is_unique |
| index_columns | 索引字段关联 | index_id, column_id, ordinal |
| relations | 外键关系 | parent_table, parent_column, child_table, child_column |
| search_index | 搜索索引 | 全文检索用扁平表（object_type, table_code, column_code, ...） |

**特点：** 所有表通过 source_id 关联 data_sources，支持多源合并；重新采集同一来源自动覆盖旧数据。

---

## 幻灯片 7：查询能力

**标题：5 种查询维度 + JSON 输出**

| 命令 | 用途 | 示例 |
|------|------|------|
| `query 关键词` | 模糊搜索表名/字段名/中文名/注释 | `dbdict query 物料` |
| `query --table` | 查某张表的全部字段 | `dbdict query --table T_BD_MATERIAL` |
| `query --column` | 反查字段出现在哪些表 | `dbdict query --column FNUMBER` |
| `query --relations` | 查询外键关系 | `dbdict query --relations T_BD_STAFF` |
| `query --stats` | 数据字典统计 | `dbdict query --stats` |
| `query --sources` | 查看数据来源列表 | `dbdict query --sources` |

**搜索策略：** 精确匹配优先，无结果时自动模糊匹配；中文/英文/注释全覆盖。

**终端显示：** CJK 字符宽度感知对齐，自动截断超长内容，支持 `--json` 输出。

---

## 幻灯片 8：AI 问答

**标题：自然语言 → 数据字典 → LLM → 回答**

[流程图]

```
用户自然语言问题
       │
       ▼
┌──────────────┐
│ 关键词提取 &   │  ← 直接用用户问题作为关键词搜索
│ 数据字典查询   │
└──────┬───────┘
       │ 相关表/字段/关系
       ▼
┌──────────────┐
│ 上下文构建     │  ← 压缩为结构化文本
│ build_context()│
└──────┬───────┘
       │
       ▼
┌──────────────┐
│ LLM API 调用  │  ← OpenAI / Anthropic / 兼容 API
└──────┬───────┘
       │
       ▼
   自然语言回答
```

**上下文构建 5 层策略：**
1. 数据字典统计概览
2. 数据来源列表
3. 关键词匹配的表和字段
4. 匹配表的完整字段清单（类型、PK/FK、注释）
5. 相关外键关系

**支持后端：** OpenAI (gpt-4o) / Anthropic (Claude) / 自定义兼容 API
**无 API Key？** `--context-only` 输出上下文，手动复制给任意 AI。

---

## 幻灯片 9：配置与使用

**标题：一条配置文件搞定所有数据源**

```yaml
# dbdict.yaml
database: data_dictionary.db

ai:
  provider: openai
  api_key: ${DBDICT_AI_API_KEY}   # 支持环境变量，不硬编码密码
  model: gpt-4o

sources:
  - name: 金蝶ERP
    type: mysql
    host: 192.168.1.10
    port: 3306
    database: kingdee
    user: root
    password: ${KINGDEE_DB_PASSWORD}

  - name: PG业务库
    type: postgresql
    host: 192.168.1.11
    port: 5432
    database: myapp
    schema: public
    user: pg
    password: ${PG_DB_PASSWORD}
```

**安全特性：** 密码用 `${环境变量名}` 引用，避免明文存储；支持 `${VAR:-default}` 语法。

---

## 幻灯片 10：快速上手

**标题：3 步开始使用**

**Step 1：安装**
```bash
pip install pyyaml          # 配置文件支持
# 按需安装：
pip install pymysql         # MySQL 采集
pip install psycopg2-binary # PostgreSQL 采集
pip install httpx           # AI 流式输出
```

**Step 2：采集**
```bash
# 从配置文件同步所有数据源
py -m dbdict collect --config dbdict.yaml --all

# 或手动指定单个数据源
py -m dbdict collect --type mysql --host 10.0.0.1 --database erp --user root --name "ERP库"
```

**Step 3：查询**
```bash
py -m dbdict query 物料 --config dbdict.yaml          # 关键词搜索
py -m dbdict query --table T_BD_MATERIAL --config dbdict.yaml  # 查表结构
py -m dbdict ask "有哪些和物料相关的表？" --config dbdict.yaml  # AI 问答
```

---

## 幻灯片 11：Claude Code 集成

**标题：在 Claude Code 中直接使用**

已内置两个 Skill：
- `/dbdict-sync` — 同步数据库元数据
- `/dbdict-query` — 查询数据字典

**示例对话：**
```
> 同步金蝶ERP的数据库
> 数据库里有哪些和物料相关的表？
> FNUMBER 字段在哪些表里出现？
```

Claude 自动调用对应 Skill 执行，无需记忆命令行参数。

---

## 幻灯片 12：项目结构

**标题：代码结构一览**

```
know-db/
├── dbdict.yaml              # 配置文件
├── data_dictionary.db       # SQLite 数据字典（运行时生成）
├── dbdict/                  # 主包
│   ├── __init__.py          # 版本号
│   ├── __main__.py          # CLI 入口 (collect / query / ask)
│   ├── schema.py            # 统一 SQLite Schema 定义
│   ├── query.py             # 查询逻辑（5 种维度）
│   ├── display.py           # 终端表格输出（CJK 宽度感知）
│   ├── ask.py               # AI 自然语言问答
│   ├── config.py            # YAML 配置加载 + 环境变量展开
│   └── collectors/          # 采集器
│       ├── base.py          # BaseCollector 抽象基类
│       ├── pdm.py           # PowerDesigner PDM 采集器
│       ├── mysql.py         # MySQL 采集器
│       ├── postgresql.py    # PostgreSQL 采集器
│       └── sqlite.py        # SQLite 采集器
├── design.md                # 设计文档
└── README.md                # 使用说明
```

**代码量：** 约 1500 行纯 Python，核心零外部依赖。

---

## 幻灯片 13：依赖策略

**标题：最小依赖，按需加载**

| 功能 | 依赖 | 说明 |
|------|------|------|
| 核心采集+查询 | 无（Python 标准库） | sqlite3, xml.etree, argparse, urllib |
| 配置文件 | PyYAML | 可选，无配置文件则纯 CLI 模式 |
| MySQL 采集 | pymysql | 懒加载，未安装友好提示 |
| PostgreSQL 采集 | psycopg2-binary | 懒加载，未安装友好提示 |
| AI 流式输出 | httpx | 未安装自动降级为 urllib 非流式 |

**设计理念：** 核心功能零依赖开箱即用，扩展能力按需安装。

---

## 幻灯片 14：设计亮点总结

**标题：为什么 dbdict 值得用？**

1. **采集查询解耦** — 新增数据源只需加一个 Collector，查询层零改动
2. **增量同步** — 重复采集自动覆盖，多源合并到同一 SQLite
3. **中文友好** — CJK 宽度对齐、中文模糊搜索、中文名/注释全覆盖
4. **AI 增强** — 自然语言问答，`--context-only` 无 API Key 也可用
5. **零依赖核心** — 纯标准库，pip install 即用
6. **Claude Code 集成** — Skill 化，对话式操作
7. **可编程** — SQLite 标准文件，可用任意工具查询；JSON 输出可接 Web/API

---

## 幻灯片 15：未来展望

**标题：后续规划**

- 🌐 **Web UI** — 浏览器可视化浏览数据字典
- 🔗 **SQL Server 支持** — 新增 SQL Server Collector
- 📊 **ER 图自动生成** — 基于外键关系自动绘制实体关系图
- 🔄 **定时同步** — cron/CI 定期采集，数据字典保持最新
- 📡 **API Server** — 轻量 HTTP 服务，供其他系统调用查询
- 🔍 **全文搜索增强** — 集成 FTS5，支持更复杂的搜索语法

---

## 设计备注

- **配色：** 深色主色调（深蓝/墨绿），强调色用亮橙或青色
- **字体：** 标题用无衬线粗体，正文用常规无衬线
- **每页：** 左侧文字，右侧配图/代码/表格，留白充足
- **架构图/流程图：** 用简洁的方框+箭头，颜色区分不同层次
- **代码块：** 深色背景 + 语法高亮风格
