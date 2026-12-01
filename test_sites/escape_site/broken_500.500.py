def main(logger):
    logger.info("the 500 handler is running")
    raise RuntimeError("the 500 handler is broken")
