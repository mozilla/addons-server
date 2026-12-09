from django.db import OperationalError

from MySQLdb import OperationalError as MySQLOperationalError
from MySQLdb.constants import ER


def is_read_only_database_error(exception):
    if not isinstance(exception, (OperationalError, MySQLOperationalError)):
        return False
    code = exception.args[0] if exception.args else None
    if len(exception.args) > 1:
        message = str(exception.args[1])
        if code == ER.OPTION_PREVENTS_STATEMENT:
            return 'read-only option' in message
        if code == ER.TABLEACCESS_DENIED_ERROR:
            return message.startswith(('INSERT command denied',
                                       'UPDATE command denied',
                                       'DELETE command denied'))
    return code in (
        ER.CANT_EXECUTE_IN_READ_ONLY_TRANSACTION,
        ER.READ_ONLY_MODE,
    )
