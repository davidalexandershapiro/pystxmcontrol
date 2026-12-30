"""The logger object the server hands to its parts.  New code should use ``logging``
directly; where the messages go is set up in ``pystxmcontrol.logs``."""

import logging
import sys

from pystxmcontrol.logs import module_name


class logger(object):
    def __init__(self, name = None):
        self._name = name

    def log(self, message = None, level = 'debug'):
        """Log under the name of the calling module, at any of the standard levels."""
        number = getattr(logging, str(level).upper(), logging.INFO)
        name = self._name or module_name(sys._getframe(1).f_globals)
        logging.getLogger(name).log(number, message, stacklevel=2)
