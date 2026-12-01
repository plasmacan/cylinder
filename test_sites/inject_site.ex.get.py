import functools


def add_header(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        response = func(*args, **kwargs)
        response.headers["Decorated"] = "yes"
        return response

    return wrapper


@add_header
def main(request, response, remainder):
    response.data = f"path is {request.path}"
    return response
