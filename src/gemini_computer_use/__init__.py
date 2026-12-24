"""Forward old imports for one release, including installs updated in place."""

import importlib
import importlib.util
import sys
import warnings

from open_computeruse import BRAND_NAME, SERVER_NAME, VERSION

warnings.warn("gemini_computer_use is deprecated and will be removed after one release. "
              "Import open_computeruse instead.", DeprecationWarning, stacklevel=2)


class _Forward:
    # An in-place update can leave old .py files here. Never load a second copy
    # of the desktop locks, authorization state or worker classes from them.
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(__name__ + ".") and fullname != __name__ + ".__main__":
            return importlib.util.spec_from_loader(fullname, self)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        name = module.__name__
        sys.modules[name] = importlib.import_module("open_computeruse" + name[len(__name__):])


sys.meta_path.insert(0, _Forward())
