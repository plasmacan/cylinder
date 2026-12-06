# Moving from PHP a page at a time

An example Cylinder app: a site part of the way through its move from PHP. A page that has a file in
`webapps/` is Cylinder's, and every other request goes on to the old site, so the site works whole at every
step of the move. `old_site.py` stands in for the PHP site, so that the example runs without PHP.

## Run it

```bash
pip install cylinder waitress jinja2
cd examples/migration
python old_site.py
```

Then, in another terminal in the same folder:

```bash
python cylinder_main.py
```

Open <http://127.0.0.1:8080>. The contact page has moved, and the other pages are the old site's. To put
Cylinder in front of a PHP site of your own, set `OLD_SITE` to where it answers, such as
`http://127.0.0.1:8081`.

## How it works

| File                           | What it does                                                                   |
| ------------------------------ | ------------------------------------------------------------------------------ |
| `site.tree.default.py`         | Sends on every request that no page serves yet, whatever its method            |
| `site.hook.early.py`           | Sends on a URL that Cylinder serves in no spelling, such as `/news/`           |
| `proxy.py`                     | Sends a request on, and the old site's answer back                             |
| `site/contact.php.page.get.py` | The page that has moved, at its old URL                                        |
| `site/new.css.page.get.py`     | Its stylesheet, from a `.page.` handler, so the old site keeps the rest of `/` |

`proxy.py` sends the old site the path as the browser sent it, and every header but those that are about
one connection. The old site gets the visitor's `Host`, so its links name the site, and learns who asked
from `X-Forwarded-For`, `X-Forwarded-Proto`, and `X-Forwarded-Host`, which replace any that the visitor
sent. The answer comes back as it is sent, compressed if it was, with every cookie, and a redirect goes
back to the browser. An upload with a length is sent on as it comes, and not held in memory. An old site
that answers one before it has read all of it, as with a `413`, is a `502`, since the whole of it is sent
first. Its `Date` and `Server` are left to the server in front, which writes its own, and a cookie that
Cylinder set before, such as a session's, goes with it. An old site that does not answer is a `502`, and
the log says why.

The contact page's form still posts to `/contact.php`, which has no `.post` file yet, so the old site takes
the message and sends the browser back to the new page.

## Moving a page

1.  Add its file under its old URL: `about.php.page.get.py` serves `/about.php`. Only the methods that have
    a file move.
2.  A URL with a slash at the end, such as `/news/`, loses it: `news.page.get.py` serves `/news`. Redirect
    `/news/` there with a `308`, from the old site or from `site.hook.early.py`, so that the page has one
    address.
3.  Once every page has moved, delete `site.tree.default.py` and `site.hook.early.py`.

## Check it

```bash
cylinder check
```

The [`cylinder` command](https://plasmacan.github.io/cylinder/cli/) finds nothing wrong, and a test keeps
it so. The tests of the example are in the repository's `tests/migration_example_test.py`.
[Moving a site to Cylinder](https://plasmacan.github.io/cylinder/migrating/) says what the move asks of a
site.
