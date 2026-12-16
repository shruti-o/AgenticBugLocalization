from llm.client import LLMClient


class BaseAgent:

    def __init__(self, llm, system_prompt):
        self.llm = llm
        self.system_prompt = system_prompt

    def reason(self, user_prompt, output_schema):

        return self.llm.generate_structured(
            system_prompt=self.system_prompt,
            user_prompt=user_prompt,
            output_schema=output_schema
        )