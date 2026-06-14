from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer


def build_learning_pdf(pdf_path, lecture_title, transcript_text, summary_data, quiz_items):
    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="LectureTitle",
            parent=styles["Title"],
            textColor=colors.HexColor("#111827"),
            fontName="Helvetica-Bold",
            fontSize=22,
            leading=27,
            spaceAfter=18,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SectionTitle",
            parent=styles["Heading2"],
            textColor=colors.HexColor("#111827"),
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=18,
            spaceBefore=8,
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            name="StudyBody",
            parent=styles["BodyText"],
            textColor=colors.HexColor("#374151"),
            fontName="Helvetica",
            fontSize=10.5,
            leading=15,
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            name="DefinitionTerm",
            parent=styles["BodyText"],
            textColor=colors.HexColor("#111827"),
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=15,
            spaceAfter=4,
        )
    )

    doc = SimpleDocTemplate(
        str(pdf_path),
        pagesize=A4,
        rightMargin=48,
        leftMargin=48,
        topMargin=54,
        bottomMargin=54,
        title=f"{lecture_title} Learning Material",
    )

    story = [
        Paragraph("LecturAI Learning Material", styles["SectionTitle"]),
        Paragraph(escape(lecture_title), styles["LectureTitle"]),
        Paragraph(
            "Generated transcript, summary, definitions, and quiz for revision.",
            styles["StudyBody"],
        ),
        Spacer(1, 14),
    ]

    key_concepts = summary_data.get("key_points") or summary_data.get("key_concepts", [])
    if key_concepts:
        story.extend(
            [
                Paragraph("Bullet Summary", styles["SectionTitle"]),
                make_bullet_list(key_concepts, styles["StudyBody"]),
                Spacer(1, 10),
            ]
        )

    short_explanation = summary_data.get("explanation") or summary_data.get("short_explanation", [])
    if short_explanation:
        story.append(Paragraph("Paragraph Summary", styles["SectionTitle"]))
        for paragraph in short_explanation:
            story.append(Paragraph(escape(paragraph), styles["StudyBody"]))
        story.append(Spacer(1, 10))

    definitions = summary_data.get("important_terms") or summary_data.get("important_definitions", [])
    if definitions:
        story.append(Paragraph("Important Terms", styles["SectionTitle"]))
        for item in definitions:
            story.append(Paragraph(escape(item["term"]), styles["DefinitionTerm"]))
            story.append(Paragraph(escape(item["definition"]), styles["StudyBody"]))
        story.append(Spacer(1, 10))

    if quiz_items:
        story.append(Paragraph("Quiz", styles["SectionTitle"]))
        for index, item in enumerate(quiz_items, start=1):
            story.append(Paragraph(escape(f"{index}. {item['question']}"), styles["DefinitionTerm"]))
            option_lines = []
            for option in item["options"]:
                label = option["id"]
                option_lines.append(f"{label}. {option['text']}")
            story.append(make_bullet_list(option_lines, styles["StudyBody"]))
            answer_text = next(
                (
                    f"{option['id']}. {option['text']}"
                    for option in item["options"]
                    if option["id"] == item["answer"]
                ),
                item["answer"],
            )
            story.append(Paragraph(escape(f"Correct Answer: {answer_text}"), styles["StudyBody"]))
        story.append(Spacer(1, 10))

    transcript_paragraphs = [part.strip() for part in str(transcript_text or "").split("\n\n") if part.strip()]
    if transcript_paragraphs:
        story.append(Paragraph("Clean Transcript", styles["SectionTitle"]))
        for paragraph in transcript_paragraphs:
            story.append(Paragraph(escape(paragraph), styles["StudyBody"]))

    doc.build(story)


def make_bullet_list(items, style):
    return ListFlowable(
        [ListItem(Paragraph(escape(str(item)), style), leftIndent=16) for item in items],
        bulletType="bullet",
        start="circle",
        leftIndent=22,
    )
