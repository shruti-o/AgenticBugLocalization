
from client import LLMClient

def main():
    llm = LLMClient()

    response = llm.generate_text(
        system_prompt="You are a hardware design assistant.",
        user_prompt="""
        Explain how a 4-bit synchronous counter works.
        Explain what happens when enable is high.
        """
    )

    print("TAMU API CONNECTION SUCCESSFUL")
    print(response)


if __name__ == "__main__":
    main()
