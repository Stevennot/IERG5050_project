"""Bind simulator time to every model conversation, including independent purchase reviews."""
from copy import copy


class SimulationClock:
    def __init__(self, model, time):
        self.model = model
        self.prefix = (f"AppWorld's authoritative current date and time is {time}. "
                       "Use this date for all comparisons, including card expiration and deadlines.\n")

    def __copy__(self):
        # Independent Responses conversations need distinct message-history buffers.
        proxy = object.__new__(type(self))
        proxy.model = copy(self.model)
        proxy.prefix = self.prefix
        return proxy

    def __call__(self, messages, tools):
        system = messages[0]
        if system["role"] != "system":
            raise ValueError("Missing system context for simulator clock.")
        if not system["content"].startswith(self.prefix):
            system["content"] = self.prefix + system["content"]
        return self.model(messages, tools)
