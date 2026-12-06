# Moving a site to Cylinder

A site on PHP, or on any other server, can move to Cylinder a page at a time. Cylinder answers the pages
that have moved, and sends every other request on to the old site, so the site works whole at every step.
PHP's one file for each URL is Cylinder's model too, so a page moves as one file.

## Cylinder in front

```text
my_webapps
    |-- site.tree.default.py            sends every other request on to the old site
    |-- site.hook.early.py              sends on a URL with a slash at the end
    |-- /site
        |-- contact.php.page.get.py     GET /contact.php, which has moved
        |-- new.css.page.get.py         GET /new.css, its stylesheet
```

A [`.tree.default` handler](routing.md#handlers-for-a-whole-tree) at the root of the site serves every
method at every path that no nearer file serves. So a page moves when its file is added, and nothing else
changes:

| Request             | Answered by                                                   |
| ------------------- | ------------------------------------------------------------- |
| `GET /contact.php`  | Cylinder                                                      |
| `POST /contact.php` | The old site, until `contact.php.page.post.py` is added       |
| `GET /about.php`    | The old site                                                  |
| `GET /news/`        | The old site, through the early hook                          |
| `GET /new.css`      | Cylinder, from a [file server](static-files.md) for that file |

A URL keeps its name, `.php` and all, so links and bookmarks still lead to it, but for a slash at its end,
[as below](#what-the-move-asks-of-the-site). The move is done when the root's two files are deleted.

The [migration example](https://github.com/plasmacan/cylinder/tree/main/examples/migration) has the
handler, the hook, and the module that sends a request on and its answer back. Its tests are in the
repository's
[`tests/migration_example_test.py`](https://github.com/plasmacan/cylinder/blob/main/tests/migration_example_test.py).
It runs with a stand-in for the PHP site, and can be put in front of a real one.

## What the move asks of the site

-   **A URL with a slash at the end reaches no page handler**, the root's `.tree.` handler included: it is
    a URL in [no spelling](routing.md#one-spelling-for-each-url) that Cylinder serves. The hooks still run,
    so the early hook sends it on. A page that moves loses the slash, as `news.page.get.py` serves `/news`,
    and `/news/` redirects there with a `308`, from the old site or from the early hook, so that the page
    has one address.
-   **A `.tree.` handler takes the whole of its tree from the old site.** A file server for `/assets` makes
    each file there that has not been copied a `404`. Copy the directory whole, or serve each moved file
    with a `.page.` handler, as the example does with its stylesheet.
-   **The root's late hooks run on the old site's answers too.** A strict Content-Security-Policy there
    would block the old pages' inline scripts, so the moved pages set theirs until the move is done.
-   **The old site gets the visitor's `Host`**, so it answers to the site's name, and its links name the
    site. It learns the visitor's address from `X-Forwarded-For` and HTTPS from `X-Forwarded-Proto`, as
    behind any [reverse proxy](deployment.md#behind-a-reverse-proxy).
