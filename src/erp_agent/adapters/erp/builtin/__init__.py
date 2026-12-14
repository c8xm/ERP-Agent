"""Built-in industrial-grade multi-tenant ERP implementation."""

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector, register_builtin_erp

__all__ = ["BuiltInERPConnector", "register_builtin_erp"]
