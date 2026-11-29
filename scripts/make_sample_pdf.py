"""Regenerate docs/policies/security-policy.pdf (the sample PDF used by the demo).

Only needed if you want to edit the sample PDF; the generated file is committed.
Requires the dev extra:  pip install -e ".[dev]"
"""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

OUT = Path(__file__).resolve().parent.parent / "docs" / "policies" / "security-policy.pdf"

PAGES = [
    ("Information Security Policy", [
        "Version 3.2. Owner: Security team. Applies to all employees and contractors of Northwind Labs.",
        "<b>1. Purpose.</b> This policy protects customer data and company systems by defining the minimum "
        "security controls every person must follow. Violations may lead to revoked access.",
        "<b>2. Device security.</b> Only company-managed laptops enrolled in device management may access "
        "source code, production systems or customer data. Full-disk encryption and automatic screen lock "
        "after 5 minutes are mandatory. Personal devices may only be used for email and Slack through the "
        "official mobile apps.",
    ]),
    ("Access Control and Authentication", [
        "<b>3. Passwords and MFA.</b> Every account must use single sign-on through Okta with multi-factor "
        "authentication (MFA). Hardware security keys (FIDO2/WebAuthn) are required for administrators. "
        "SMS codes are not an accepted second factor.",
        "<b>4. Least privilege.</b> Access is granted per role and reviewed quarterly by managers. "
        "Production write access is time-limited and requested through the just-in-time access tool.",
        "<b>5. API key rotation.</b> Production API keys and service credentials must be stored in the "
        "secrets manager and rotated at least every 90 days, or immediately if exposure is suspected. "
        "Keys must never be committed to source control, pasted into tickets or shared in chat.",
    ]),
    ("Data Classification and Breach Notification", [
        "<b>6. Data classification.</b> Data is classified as Public, Internal, Confidential or Restricted. "
        "Customer personal data is Restricted: it must be encrypted at rest and in transit, and must not be "
        "copied to local machines or non-approved SaaS tools, including AI assistants that are not approved "
        "by the Security team.",
        "<b>7. Breach notification.</b> Suspected exposure of customer data must be reported to the security "
        "on-call within 1 hour of discovery. The Security team assesses impact and, where required, notifies "
        "affected customers and regulators within 72 hours.",
        "<b>8. Exceptions.</b> Exceptions to this policy require written approval from the CISO and expire "
        "after 6 months.",
    ]),
]


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    styles = getSampleStyleSheet()
    story = []
    for i, (heading, paras) in enumerate(PAGES):
        story.append(Paragraph(heading, styles["Heading1"]))
        for p in paras:
            story += [Paragraph(p, styles["BodyText"]), Spacer(1, 8)]
        if i < len(PAGES) - 1:
            story.append(PageBreak())
    # The `title` metadata is what the loader uses as the document title.
    SimpleDocTemplate(str(OUT), pagesize=A4, title="Information Security Policy",
                      author="Northwind Labs Security").build(story)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
