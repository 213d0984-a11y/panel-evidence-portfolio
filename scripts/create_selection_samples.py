"""Regenerate the fictional, redistributable selection PDFs with ReportLab (authoring only)."""
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

OUTPUT = Path(__file__).resolve().parents[1] / "sample_data/pdfs/selection"


def write_sheet(name, title, models):
    doc = Canvas(str(OUTPUT / name), pagesize=(595, 770), invariant=True)
    doc.setTitle(title + " | Fictional product data")
    doc.setAuthor("Panel Evidence")
    ink, teal = "#112833", "#00685C"
    for page, (code, rows) in enumerate(models, 1):
        def line(x, y, text, size=12, bold=False, color=ink):
            doc.setFillColor(HexColor(color))
            doc.setFont("Helvetica-Bold" if bold else "Helvetica", size)
            doc.drawString(x, y, text)
        doc.setFillColor(HexColor(ink))
        doc.rect(0, 720, 595, 50, fill=1, stroke=0)
        line(35, 739, "PANEL EVIDENCE    /    DEMO ELECTRIC", 11, True, "#FFFFFF")
        line(429, 739, "FICTIONAL DATA", 11, True, "#70F5BC")
        line(35, 677, title, 17, True, teal)
        line(35, 632, "Product datasheet", 14, True)
        line(286, 632, code, 14, True)
        for index, (label, value) in enumerate(rows):
            y = 582 - 38*index
            if index % 2 == 0:
                doc.setFillColor(HexColor("#E7F3F0"))
                doc.rect(27, y-12, 541, 37, fill=1, stroke=0)
            line(36, y, label)
            line(286, y, value, 12, True)
        line(35, 87, "Demonstration only", 12, True, teal)
        line(35, 65, "These products and their ratings are fictional. Do not use for design or procurement.", 11)
        line(35, 30, "DEMO ELECTRIC    /    PRODUCT SELECTION", 9, True)
        line(508, 30, f"{page}  /  {len(models)}", 10, True)
        doc.showPage()
    doc.save()


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True)
    write_sheet("demo_power_supply.pdf", "DC power supplies", [
        (model, [("Product or component type","Power supply"), ("Device presentation","Complete product"),
                 ("Rated input voltage", "100 to 240 VAC"), ("Operating input voltage","85 to 264 VAC"),
                 ("Output voltage","24 VDC"), ("Rated output power",capacity), ("Rated output current",current)])
        for model,capacity,current in [("DE-PS31","30 W","1.25 A"),("DE-PS62","0.06 kW","2.5 A")]])
    write_sheet("demo_pushbutton.pdf", "Illuminated push-buttons", [
        (model, [("Product or component type","Illuminated push-button"), ("Device presentation","Complete product"),
                 ("Mounting diameter","22 mm"), ("Operator shape","Round"), ("Operator color","Green"),
                 ("Type of operator",action), ("Light source","LED"), ("Lamp voltage",volts),
                 ("Contacts type and composition",contacts), ("Contact rating","3 A at 240 V, AC-15")])
        for model,action,volts,contacts in [("DE-PB11","Spring return","24 V DC","1 NO + 1 NC"),
                                           ("DE-PB12","Momentary","120 V AC","1 NO")]])


if __name__=="__main__":
    main()
