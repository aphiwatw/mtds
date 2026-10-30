"""Enable `python -m app` and the `mtds` console script to start the server.

Host/port come from the environment (MTDS_HOST / MTDS_PORT), loaded from .env.
"""
from . import app
from .config import Config


def main():
    app.run(host=Config.HOST, port=Config.PORT, debug=False)


if __name__ == "__main__":
    main()
