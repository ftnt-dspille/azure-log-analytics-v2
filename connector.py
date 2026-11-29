"""Azure Log Analytics v2 connector entry point."""

from connectors.core.connector import Connector, ConnectorError, get_logger

from .connections import AzureClient, MANAGEMENT_SCOPE, LOGANALYTICS_SCOPE
from .operations import operations

logger = get_logger('azure-log-analytics-v2')


class AzureLogAnalyticsV2(Connector):
    def execute(self, config, operation, params, **kwargs):
        action = operations.get(operation)
        if action is None:
            raise ConnectorError('Unsupported operation: {0}'.format(operation))
        logger.info('Executing action {0}'.format(operation))
        return action(config, params or {}, **kwargs)

    def check_health(self, config, **kwargs):
        """Acquires a token for each Azure service: proves the app, the secret and the tenant."""
        client = AzureClient(config)
        client.token(MANAGEMENT_SCOPE)
        client.token(LOGANALYTICS_SCOPE)
        return True
