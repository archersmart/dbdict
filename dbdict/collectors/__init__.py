"""数据库元数据采集器"""

from dbdict.collectors.base import BaseCollector
from dbdict.collectors.pdm import PdmCollector
from dbdict.collectors.mysql import MySQLCollector
from dbdict.collectors.postgresql import PostgreSQLCollector
from dbdict.collectors.sqlite import SQLiteCollector

COLLECTOR_MAP: dict[str, type[BaseCollector]] = {
    "pdm": PdmCollector,
    "mysql": MySQLCollector,
    "postgresql": PostgreSQLCollector,
    "sqlite": SQLiteCollector,
}

__all__ = [
    "BaseCollector",
    "PdmCollector",
    "MySQLCollector",
    "PostgreSQLCollector",
    "SQLiteCollector",
    "COLLECTOR_MAP",
]
