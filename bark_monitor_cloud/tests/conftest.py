"""Keep the suite hermetic: ignore the developer's ``bark_monitor_cloud/.env``.

The server reads that file for local defaults (SMTP relay, Matrix
bot, secret key). Tests must not inherit it — several assert the
"unconfigured" defaults, and one exercises real SMTP against a local
relay. Import order matters: pytest imports this module before any
test module imports ``bark_monitor_cloud``.
"""

import os

os.environ["BARK_CLOUD_NO_DOTENV"] = "1"
