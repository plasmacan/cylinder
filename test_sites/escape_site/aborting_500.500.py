def main(logger, abort):
    logger.info("the 500 handler is running")
    abort(500)
