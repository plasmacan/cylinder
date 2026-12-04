def main(response, logger, store, ban_id):
    store.unban(ban_id)
    logger.info("Lifted ban %s", ban_id)
    response.status_code = 204
    return response
