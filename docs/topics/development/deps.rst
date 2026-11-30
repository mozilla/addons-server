==========================
Adding Python Dependencies
==========================

In the Python 3.7 development container, download the pinned release and
generate its hash.

.. code-block:: bash

    python -m pip download --no-deps --dest .cache/requirements 'PackageName==1.2.3'
    python -m pip hash .cache/requirements/PackageName-1.2.3-py3-none-any.whl

Use the downloaded filename in the second command. Add the pinned version and
its ``--hash`` option to the relevant requirements file. Include a hash for
each release artifact used by the supported builds.
