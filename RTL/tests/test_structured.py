from llm.client import LLMClient
from schemas.rtl_analysis import RTLAnalysis
from prompts.rtl_prompt import (
    BASE_INVESTIGATION_PROMPT,
    RTL_AGENT_PROMPT
)


def test_structured():

    llm = LLMClient()

    user_prompt = """
    Analyze the following RTL module.

    REQUIREMENT:
    The counter should increment by one on every rising clock edge
    when enable is high. When rst is high, count should reset to zero.

    RTL SOURCE:

    module counter (
        input logic clk,
        input logic rst,
        input logic enable,
        output logic [3:0] count
    );

        always_ff @(posedge clk) begin
            if (rst)
                count <= 4'b0000;
            else if (enable)
                count <= count - 1;
        end

    endmodule

    Identify any potential implementation bugs.
    Reference the relevant source lines.
    """

    result = llm.generate_structured(
        system_prompt=(
            BASE_INVESTIGATION_PROMPT + "\n" + RTL_AGENT_PROMPT
        ),
        user_prompt=user_prompt,
        output_schema=RTLAnalysis
    )

    assert isinstance(result, RTLAnalysis)

    print("\nSTRUCTURED OUTPUT SUCCESSFUL")
    print(result.model_dump_json(indent=4))

    for finding in result.findings:
        print("\nFinding:", finding.finding_id)
        print("Type:", finding.finding_type)
        print("Description:", finding.description)


if __name__ == "__main__":
    test_structured()