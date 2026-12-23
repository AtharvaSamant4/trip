class ProductError(Exception):
    """Public stable code and safe user message; never include upstream bodies or filenames."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        self.code, self.message, self.retryable = code, message, retryable
        super().__init__(message)


class LeaseLost(ProductError):
    def __init__(self):
        super().__init__("lease_lost", "Processing ownership changed; the job will be recovered.")
