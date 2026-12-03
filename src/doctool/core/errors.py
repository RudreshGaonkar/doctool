class ToolError(Exception):
    def __init__(self, code, message, hint="", exit_code=1):
        super().__init__(message)
        self.code = code
        self.hint = hint
        self.exit_code = exit_code

    def as_dict(self):
        return {"error": self.code, "message": str(self), "hint": self.hint}
