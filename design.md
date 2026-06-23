# dbdict — 通用数据库数据字典工具

## 1. 背景与动机

原有工具 `pdm_to_sqlite.py` + `query_dict.py` 专门用于将 PowerDesigner `.pdm` 文件解析为 SQLite 数据字典库，并通过 CLI 进行多维查询。在实际工作中，我们需要了解的不仅是 PDM 模型，还有运行中的 MySQL、PostgreSQL 等数据库的结构。

**核心痛点**：面对一个有 6000+ 张表的 ERP 系统，"物料相关的表在哪"、"FNUMBER 字段出现在哪些表"这类问题，靠翻数据库或文档极低效。

**通用化目标**：将采集层抽象化，支持从任意数据库采集元数据，统一存入 SQLite，用同一套查询工具检索。

## 2. 架构设计

```
┌─────────────────────────────────────────────────────┐
│                   dbdict query                       │
│              (统一查询，与数据源无关)                    │
└──────────────────────┬──────────────────────────────┘
                       │ 读写
┌──────────────────────┴──────────────────────────────┐
│              SQLite 数据字典 (统一 schema)              │
└──────────────────────┬──────────────────────────────┘
                       │ 写入
     ┌─────────┬───────┼────────┬──────────┐
     │         │       │        │          │
┌────┴───┐ ┌───┴──┐ ┌──┴───┐ ┌──┴───┐ ┌───┴────┐
│  PDM   │ │MySQL │ │  PG  │ │SQLite│ │ SQL    │
│Collector│ │Collector│ │Collector│ │Collector│ │Server │
│ (已有)  │ │(新增) │ │(新增) │ │(新增) │ │(新增)  │
└────────┘ └──────┘ └──────┘ └──────┘ └────────┘
```

**关键分离**：

- **采集层**：每种数据源一个 Collector，负责读取元数据并写入统一 SQLite
- **查询层**：只依赖 SQLite schema，与数据源完全无关（已有实现基本可直接复用）

## 3. 统一 SQLite Schema

### 3.1 data_sources（替代原 source_files）

```sql
CREATE TABLE data_sources (
    id              INTEGER PRIMARY KEY,
    source_type     TEXT NOT NULL,       -- 'pdm' | 'mysql' | 'postgresql' | 'sqlite' | 'sqlserver'
    source_name     TEXT NOT NULL,       -- 来源标识名（如 "金蝶ERP"）
    connection_info TEXT,                -- 连接信息（文件路径、host:port/db 等，脱敏）
    schema_name     TEXT,                -- 数据库 schema 名（PG/SQL Server 需要）
    file_hash       TEXT,                -- 文件来源时的 SHA1（PDM）
    collected_at    TEXT NOT NULL,       -- 采集时间 ISO8601
    UNIQUE(source_type, source_name, COALESCE(schema_name, ''))
);
```

### 3.2 tables

```sql
CREATE TABLE tables (
    id              INTEGER PRIMARY KEY,
    source_id       INTEGER NOT NULL REFERENCES data_sources(id) ON DELETE CASCADE,
    source_object_id TEXT,              -- 源系统中的对象 ID（PDM 的 pdm_id，MySQL 的 table_schema.table_name）
    schema_name     TEXT,               -- 所属 schema（PG/SQL Server）
    table_code      TEXT NOT NULL,      -- 表代码/英文名
    table_name      TEXT,               -- 表中文名/注释
    comment         TEXT,               -- 表注释
    UNIQUE(source_id, table_code)
);
```

### 3.3 columns

```sql
CREATE TABLE columns (
    id              INTEGER PRIMARY KEY,
    table_id        INTEGER NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
    source_object_id TEXT,
    ordinal         INTEGER NOT NULL,    -- 字段顺序
    column_code     TEXT NOT NULL,       -- 字段代码/英文名
    column_name     TEXT,                -- 字段中文名
    data_type       TEXT,                -- 数据类型
    length          INTEGER,             -- 长度
    precision       INTEGER,             -- 精度
    nullable        INTEGER NOT NULL DEFAULT 1,
    default_value   TEXT,
    comment         TEXT,
    is_primary_key  INTEGER NOT NULL DEFAULT 0,
    is_foreign_key  INTEGER NOT NULL DEFAULT 0,
    UNIQUE(table_id, column_code)
);
```

### 3.4 table_keys / key_columns

```sql
CREATE TABLE table_keys (
    id              INTEGER PRIMARY KEY,
    table_id        INTEGER NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
    source_object_id TEXT,
    key_code        TEXT,                -- 键代码
    key_name        TEXT,                -- 键名称
    constraint_name TEXT,                -- 约束名
    is_primary_key  INTEGER NOT NULL DEFAULT 0,
    UNIQUE(table_id, key_code)
);

CREATE TABLE key_columns (
    key_id          INTEGER NOT NULL REFERENCES table_keys(id) ON DELETE CASCADE,
    column_id       INTEGER NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
    ordinal         INTEGER NOT NULL,
    PRIMARY KEY(key_id, column_id, ordinal)
);
```

### 3.5 indexes / index_columns

```sql
CREATE TABLE indexes (
    id              INTEGER PRIMARY KEY,
    table_id        INTEGER NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
    source_object_id TEXT,
    index_code      TEXT,
    index_name      TEXT,
    is_unique       INTEGER NOT NULL DEFAULT 0,
    is_clustered    INTEGER NOT NULL DEFAULT 0,
    comment         TEXT,
    UNIQUE(table_id, index_code)
);

CREATE TABLE index_columns (
    index_id        INTEGER NOT NULL REFERENCES indexes(id) ON DELETE CASCADE,
    column_id       INTEGER NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
    ordinal         INTEGER NOT NULL,
    PRIMARY KEY(index_id, column_id, ordinal)
);
```

### 3.6 relations

```sql
CREATE TABLE relations (
    id              INTEGER PRIMARY KEY,
    source_id       INTEGER NOT NULL REFERENCES data_sources(id) ON DELETE CASCADE,
    source_object_id TEXT,
    relation_code   TEXT,
    relation_name   TEXT,
    comment         TEXT,
    parent_table_id INTEGER REFERENCES tables(id) ON DELETE CASCADE,
    parent_column_id INTEGER REFERENCES columns(id) ON DELETE CASCADE,
    child_table_id  INTEGER REFERENCES tables(id) ON DELETE CASCADE,
    child_column_id INTEGER REFERENCES columns(id) ON DELETE CASCADE,
    parent_table_code TEXT,
    parent_column_code TEXT,
    child_table_code  TEXT,
    child_column_code TEXT
);
```

### 3.7 search_index

```sql
CREATE TABLE search_index (
    id              INTEGER PRIMARY KEY,
    object_type     TEXT NOT NULL,       -- 'table' | 'column'
    source_name     TEXT,
    schema_name     TEXT,
    table_code      TEXT,
    table_name      TEXT,
    column_code     TEXT,
    column_name     TEXT,
    data_type       TEXT,
    comment         TEXT
);
```

### 3.8 索引

```sql
CREATE INDEX idx_tables_code ON tables(table_code COLLATE NOCASE);
CREATE INDEX idx_tables_name ON tables(table_name);
CREATE INDEX idx_columns_code ON columns(column_code COLLATE NOCASE);
CREATE INDEX idx_columns_name ON columns(column_name);
CREATE INDEX idx_columns_table_id ON columns(table_id);
CREATE INDEX idx_rel_parent_table ON relations(parent_table_id);
CREATE INDEX idx_rel_child_table ON relations(child_table_id);
CREATE INDEX idx_search_type ON search_index(object_type);
CREATE INDEX idx_search_table_code ON search_index(table_code COLLATE NOCASE);
CREATE INDEX idx_search_column_code ON search_index(column_code COLLATE NOCASE);
```

## 4. 采集器接口设计

### BaseCollector

```python
class BaseCollector(ABC):
    """数据库元数据采集器基类"""

    def __init__(self, source_name: str, **kwargs):
        self.source_name = source_name

    @abstractmethod
    def collect(self, conn: sqlite3.Connection) -> dict[str, int]:
        """采集元数据并写入 SQLite，返回统计信息"""
        ...

    @abstractmethod
    def test_connection(self) -> bool:
        """测试数据源是否可达"""
        ...
```

每个 Collector 的 `collect()` 方法负责：

1. 在 `data_sources` 表中插入来源记录
2. 读取源数据元数据
3. 映射为统一 schema 写入 SQLite
4. 重建 `search_index`
5. 返回 `{"tables": N, "columns": M, ...}` 统计

### 各采集器元数据查询策略

| 数据源 | 查询方式 | 核心系统表/视图 |
|--------|----------|----------------|
| PDM | XML 解析 | PowerDesigner 私有 XML 格式 |
| MySQL | `INFORMATION_SCHEMA` | `TABLES`, `COLUMNS`, `STATISTICS`, `KEY_COLUMN_USAGE`, `REFERENTIAL_CONSTRAINTS` |
| PostgreSQL | `information_schema` + `pg_catalog` | `pg_class`, `pg_attribute`, `pg_constraint`, `pg_index` |
| SQLite | `PRAGMA` | `table_info`, `index_list`, `foreign_key_list` |

## 5. AI 问答设计

### 架构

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

### 上下文构建策略

`ask` 命令的核心是 `build_context()`，它会：

1. **统计概览**：数据来源数、表数、字段数、索引数、关系数
2. **数据来源列表**：每个来源的类型、名称、表/字段数量
3. **关键词搜索结果**：用用户问题作为关键词，搜索匹配的表和字段
4. **完整字段清单**：对匹配的表，列出全部字段详情（类型、PK/FK、注释）
5. **外键关系**：与关键词相关的表间关系

### AI 后端配置

| 环境变量 | 说明 | 默认值 |
|---------|------|--------|
| `DBDICT_AI_PROVIDER` | AI 提供商：`openai` 或 `anthropic` | `openai` |
| `DBDICT_AI_API_KEY` | API Key | — |
| `DBDICT_AI_MODEL` | 模型名称 | `gpt-4o` / `claude-sonnet-4-6-20250514` |
| `DBDICT_AI_BASE_URL` | OpenAI 兼容 API 自定义地址 | — |

### `--context-only` 模式

只输出上下文不调用 AI。用途：
- 调试上下文质量
- 手动复制给任何 AI（ChatGPT、Claude、通义千问等）
- 集成到其他工作流

## 6. CLI 设计

```
dbdict collect --type pdm     --source ./ --name "金蝶ERP"    --db dict.db
dbdict collect --type mysql   --host x --port 3306 --database mydb --user root --name "业务库" --db dict.db
dbdict collect --type postgresql --host x --port 5432 --database mydb --schema public --user pg --name "PG库" --db dict.db
dbdict collect --type sqlite  --source app.db --name "本地库" --db dict.db

dbdict query 物料             --db dict.db
dbdict query --table T_BD_MATERIAL  --db dict.db
dbdict query --column FNUMBER       --db dict.db
dbdict query --relations T_BD_STAFF --db dict.db
dbdict query --stats                --db dict.db
dbdict query --sources              --db dict.db

dbdict ask "数据库里有哪些和物料相关的表？" --db dict.db
dbdict ask "T_BD_MATERIAL 的结构？" --context-only --db dict.db
```

## 7. 项目结构

```
know-db/
├── design.md                  # 本文档
├── dbdict/                    # 主包
│   ├── __init__.py
│   ├── __main__.py            # CLI 入口 (collect / query / ask)
│   ├── schema.py              # 统一 SQLite schema
│   ├── query.py               # 查询逻辑
│   ├── display.py             # 终端表格/JSON 输出
│   ├── ask.py                 # AI 自然语言问答
│   ├── collectors/
│   │   ├── __init__.py
│   │   ├── base.py            # BaseCollector 抽象类
│   │   ├── pdm.py             # PDM 采集器
│   │   ├── mysql.py           # MySQL 采集器
│   │   ├── postgresql.py      # PostgreSQL 采集器
│   │   └── sqlite.py          # SQLite 采集器
```

## 8. 依赖策略

- **核心（采集+查询）**：仅 Python 标准库（`sqlite3`, `xml.etree.ElementTree`, `argparse`）
- **MySQL 采集**：`pymysql`（纯 Python，无需系统依赖）
- **PostgreSQL 采集**：`psycopg2`（或 `psycopg2-binary`）
- **SQLite 采集**：标准库即可
- **PDM 采集**：标准库即可
- **AI 问答（流式）**：`httpx`（未安装则自动降级为 `urllib` 非流式）

数据库驱动和 AI 库均采用懒加载策略：只在用户选择对应功能时才 import，未安装则给出友好提示。

## 9. 兼容性

- 生成的 SQLite 与原有 `data_dictionary.db` 的查询逻辑兼容
- 原 `pdm_to_sqlite.py` + `query_dict.py` 可继续独立使用
- 新工具是对原有能力的超集扩展
