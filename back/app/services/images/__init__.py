"""AI images.

* ``models`` — the models a user can pick, their published prices and the
  credits each costs (the price the server gives, ``ai_prices``);
* ``generate`` — one OpenRouter call and its failure codes, the JPEG;
* ``jobs`` — the request (validation, credit check), the worker's run (store,
  then charge) and the read the dialog polls.

The routes are ``api/routes/images.py``; the task ``tasks/images.py``.
"""
