def main(response, *args, option="keyword-default", **kwargs):
    response.data = f"{args} {option} {kwargs}"
    return response
