# Adding a language

Each language has two files. `XX` is its two-letter code, for example `de`.

1. Copy `static/lang-en.js` to `static/lang-XX.js`. In it, change `LANGS.en = 'English'` to `LANGS.XX` with the language's own name, and
   `I18N.en` to `I18N.XX`. Translate the texts.
2. Copy `gabo/lang/en.py` to `gabo/lang/XX.py` and translate `MSG`. `ERRNO` can hold translated system messages; see `hu.py`.
3. Add `<script src="lang-XX.js"></script>` to `static/index.html`, and the module to `gabo/lang/__init__.py`.
   Add the code to the two language lists in `install.sh` (search for `|fr|`), too.
4. Run `python3 -m unittest discover tests`. It reports missing texts and placeholders.

Rules:

- Keep the keys, the placeholders (`{0}`, `{1}`), the HTML tags and the key names (`Ctrl+F`) as they are.
- Some texts are functions, because the plural depends on a number: ``n => `${n} item${n === 1 ? '' : 's'}` ``. Write the rule of your
  language there.
- A missing text is shown in English.

The install wizard is only in English and Hungarian.
