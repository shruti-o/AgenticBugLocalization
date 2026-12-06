from schemas.rtl_analysis import (
    RTLAnalysis,
    RTLFinding,
    SourceReference
)


def test_schema():

    result = RTLAnalysis(
        task_summary="Analyze a 4-bit counter.",
        relevant_modules=["counter"],

        findings=[
            RTLFinding(
                finding_id="F001",
                description="Counter decrements instead of increments.",
                finding_type="POTENTIAL_BUG",

                source_references=[
                    SourceReference(
                        file_path="counter.sv",
                        line_start=15,
                        line_end=15,
                        signal="count"
                    )
                ],

                related_signals=["count", "enable"],

                explanation=(
                    "The counter uses count - 1 when enable is high, "
                    "but the requirement specifies count + 1."
                )
            )
        ],

        potential_root_causes=[
            "Incorrect arithmetic operation."
        ],

        missing_information=[],

        recommended_next_steps=[
            "Replace count - 1 with count + 1."
        ],

        limitations=[
            "Static RTL analysis only."
        ]
    )

    print("SCHEMA VALIDATION SUCCESSFUL")
    print(result.model_dump_json(indent=4))


if __name__ == "__main__":
    test_schema()