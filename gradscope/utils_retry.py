import random
import time

def retry_call(fn, attempts=5, base_delay=.25, max_delay=30, retry_on=(Exception,)):
    for attempt in range(max(1, attempts)):
        try:
            return fn()
        except retry_on:
            if attempt == attempts - 1:
                raise
            time.sleep(min(max_delay, base_delay * (2 ** attempt)) * (.8 + random.random() * .4))
