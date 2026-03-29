import csv
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db.models.functions import TruncMonth
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .models import Expense

BUDGET_LIMIT = Decimal('5000.00')

CATEGORY_KEYWORDS = {
    'Food': ['food', 'pizza', 'burger', 'lunch', 'dinner', 'breakfast', 'cafe', 'coffee', 'tea', 'swiggy', 'zomato', 'restaurant'],
    'Travel': ['uber', 'ola', 'taxi', 'bus', 'train', 'flight', 'petrol', 'fuel', 'diesel', 'metro', 'auto', 'travel'],
    'Shopping': ['amazon', 'flipkart', 'mall', 'shopping', 'clothes', 'shirt', 'dress', 'shoes', 'grocery', 'store'],
    'Bills': ['bill', 'electricity', 'water', 'internet', 'wifi', 'rent', 'recharge', 'subscription', 'insurance', 'emi'],
}


def escape_pdf_text(value):
    return value.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')


def build_pdf_report(title, lines):
    page_width = 595
    page_height = 842
    margin_x = 48
    start_y = 790
    line_height = 18
    lines_per_page = 38

    all_lines = [title, ''] + lines
    pages = []
    for index in range(0, len(all_lines), lines_per_page):
        chunk = all_lines[index:index + lines_per_page]
        commands = ['BT', '/F1 12 Tf']
        y_position = start_y
        for line in chunk:
            safe_line = escape_pdf_text(line[:110])
            commands.append(f'1 0 0 1 {margin_x} {y_position} Tm ({safe_line}) Tj')
            y_position -= line_height
        commands.append('ET')
        pages.append('\n'.join(commands))

    objects = []
    page_ids = []
    font_id = 3
    pages_id = 2
    next_object_id = 4

    for page_content in pages:
        content_bytes = page_content.encode('latin-1', errors='replace')
        content_id = next_object_id
        page_id = next_object_id + 1
        next_object_id += 2
        page_ids.append(page_id)
        objects.append((content_id, f'<< /Length {len(content_bytes)} >>\nstream\n{page_content}\nendstream'.encode('latin-1')))
        objects.append((
            page_id,
            (
                f'<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {page_width} {page_height}] '
                f'/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>'
            ).encode('latin-1')
        ))

    kids = ' '.join(f'{page_id} 0 R' for page_id in page_ids)
    objects.insert(0, (pages_id, f'<< /Type /Pages /Count {len(page_ids)} /Kids [{kids}] >>'.encode('latin-1')))
    objects.insert(0, (font_id, b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'))
    objects.insert(0, (1, b'<< /Type /Catalog /Pages 2 0 R >>'))
    objects.sort(key=lambda item: item[0])

    pdf = bytearray(b'%PDF-1.4\n')
    offsets = [0]
    for object_id, payload in objects:
        offsets.append(len(pdf))
        pdf.extend(f'{object_id} 0 obj\n'.encode('latin-1'))
        pdf.extend(payload)
        pdf.extend(b'\nendobj\n')

    xref_start = len(pdf)
    pdf.extend(f'xref\n0 {len(offsets)}\n'.encode('latin-1'))
    pdf.extend(b'0000000000 65535 f \n')
    for offset in offsets[1:]:
        pdf.extend(f'{offset:010d} 00000 n \n'.encode('latin-1'))
    pdf.extend(
        (
            f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n'
            f'startxref\n{xref_start}\n%%EOF'
        ).encode('latin-1')
    )
    return bytes(pdf)


def predict_category(title, description=''):
    content = f'{title} {description}'.lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(keyword in content for keyword in keywords):
            return category
    return 'Other'


def get_expense_payload(request):
    title = request.POST.get('title', '').strip()
    description = request.POST.get('description', '').strip()
    selected_category = request.POST.get('category', '').strip()
    predicted_category = predict_category(title, description)
    category = predicted_category if selected_category == 'auto' else selected_category
    return {
        'title': title,
        'amount': request.POST.get('amount', '').strip(),
        'category': category or predicted_category,
        'date': request.POST.get('date', '').strip(),
        'description': description,
        'predicted_category': predicted_category,
        'selected_category': selected_category or 'auto',
    }


def get_period_dates(period):
    today = timezone.localdate()
    if period == 'today':
        return today, today
    if period == 'week':
        start_date = today - timedelta(days=today.weekday())
        return start_date, today
    if period == 'month':
        start_date = today.replace(day=1)
        return start_date, today
    return None, None


def get_filtered_expenses(request, user):
    expenses = Expense.objects.filter(user=user)

    period = request.GET.get('period', '').strip()
    search_query = request.GET.get('q', '').strip()
    category_filter = request.GET.get('category', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    quick_start_date, quick_end_date = get_period_dates(period)
    if period and quick_start_date and not start_date and not end_date:
        start_date = quick_start_date.isoformat()
        end_date = quick_end_date.isoformat()

    if search_query:
        expenses = expenses.filter(title__icontains=search_query)

    if category_filter:
        expenses = expenses.filter(category=category_filter)

    if start_date:
        expenses = expenses.filter(date__gte=start_date)

    if end_date:
        expenses = expenses.filter(date__lte=end_date)

    filters = {
        'period': period,
        'q': search_query,
        'category': category_filter,
        'start_date': start_date,
        'end_date': end_date,
    }
    return expenses, filters


def signup(request):
    if request.user.is_authenticated:
        return redirect('dashboard')

    if request.method == 'POST':
        form = UserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            return redirect('dashboard')
    else:
        form = UserCreationForm()

    return render(request, 'registration/signup.html', {'form': form})


@login_required
def dashboard(request):
    expenses, filters = get_filtered_expenses(request, request.user)

    total = expenses.aggregate(total_amount=Sum('amount'))['total_amount'] or 0
    category_totals = (
        expenses.values('category')
        .annotate(total_amount=Sum('amount'))
        .order_by('-total_amount', 'category')
    )
    category_totals = list(category_totals)
    monthly_totals_raw = list(
        expenses.annotate(month=TruncMonth('date'))
        .values('month')
        .annotate(total_amount=Sum('amount'))
        .order_by('month')
    )
    max_month_total = max((item['total_amount'] or 0 for item in monthly_totals_raw), default=0)
    monthly_totals = []
    for item in monthly_totals_raw:
        amount = item['total_amount'] or 0
        monthly_totals.append({
            'label': item['month'].strftime('%b %Y'),
            'total_amount': amount,
            'bar_width': (amount / max_month_total * 100) if max_month_total else 0,
        })
    today = timezone.localdate()
    current_month_total = (
        Expense.objects.filter(
            user=request.user,
            date__year=today.year,
            date__month=today.month,
        ).aggregate(total_amount=Sum('amount'))['total_amount'] or 0
    )
    current_month_total_decimal = Decimal(str(current_month_total))
    budget_used_percent = float((current_month_total_decimal / BUDGET_LIMIT) * 100) if BUDGET_LIMIT else 0
    remaining_budget = BUDGET_LIMIT - current_month_total_decimal
    expenses = expenses.order_by('-date', '-id')

    context = {
        'expenses': expenses,
        'total': total,
        'category_totals': category_totals,
        'monthly_totals': monthly_totals,
        'category_chart_labels': [item['category'] for item in category_totals],
        'category_chart_values': [float(item['total_amount'] or 0) for item in category_totals],
        'monthly_chart_labels': [item['label'] for item in monthly_totals],
        'monthly_chart_values': [float(item['total_amount'] or 0) for item in monthly_totals],
        'budget_limit': BUDGET_LIMIT,
        'current_month_total': current_month_total,
        'budget_used_percent': min(budget_used_percent, 100),
        'budget_remaining': remaining_budget,
        'budget_exceeded': current_month_total_decimal > BUDGET_LIMIT,
        'current_month_label': today.strftime('%B %Y'),
        'categories': Expense.CATEGORY_CHOICES,
        'filters': filters,
    }

    return render(request, 'dashboard.html', context)


@login_required
def add_expense(request):
    if request.method == 'POST':
        payload = get_expense_payload(request)
        Expense.objects.create(
            user=request.user,
            title=payload['title'],
            amount=payload['amount'],
            category=payload['category'],
            date=payload['date'],
            description=payload['description'],
        )

        return redirect('dashboard')

    context = {
        'page_title': 'Add Expense',
        'button_label': 'Save Expense',
        'expense': None,
        'categories': Expense.CATEGORY_CHOICES,
        'predicted_category': 'Other',
        'selected_category': 'auto',
    }
    return render(request, 'expense_form.html', context)


@login_required
def edit_expense(request, expense_id):
    expense = get_object_or_404(Expense, id=expense_id, user=request.user)

    if request.method == 'POST':
        payload = get_expense_payload(request)
        expense.title = payload['title']
        expense.amount = payload['amount']
        expense.category = payload['category']
        expense.date = payload['date']
        expense.description = payload['description']
        expense.save()
        return redirect('dashboard')

    context = {
        'page_title': 'Edit Expense',
        'button_label': 'Update Expense',
        'expense': expense,
        'categories': Expense.CATEGORY_CHOICES,
        'predicted_category': predict_category(expense.title, expense.description),
        'selected_category': expense.category,
    }
    return render(request, 'expense_form.html', context)


@login_required
def delete_expense(request, expense_id):
    expense = get_object_or_404(Expense, id=expense_id, user=request.user)
    if request.method == 'POST':
        expense.delete()
    return redirect('dashboard')


@login_required
def export_expenses_csv(request):
    expenses, _ = get_filtered_expenses(request, request.user)
    expenses = expenses.order_by('-date', '-id')

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="expenses.csv"'

    writer = csv.writer(response)
    writer.writerow(['Title', 'Amount', 'Category', 'Date', 'Description'])

    for expense in expenses:
        writer.writerow([
            expense.title,
            expense.amount,
            expense.category,
            expense.date.strftime('%Y-%m-%d'),
            expense.description,
        ])

    return response


@login_required
def export_expenses_pdf(request):
    expenses, filters = get_filtered_expenses(request, request.user)
    expenses = expenses.order_by('-date', '-id')

    summary_line = (
        f'Filters: period={filters["period"] or "custom"}, '
        f'category={filters["category"] or "all"}, '
        f'date={filters["start_date"] or "-"} to {filters["end_date"] or "-"}'
    )
    lines = [summary_line, '']
    total_amount = Decimal('0')
    for expense in expenses:
        total_amount += Decimal(str(expense.amount))
        lines.append(
            f'{expense.date:%Y-%m-%d} | {expense.title} | {expense.category} | Rs. {expense.amount:.2f} | {expense.description or "-"}'
        )

    lines.append('')
    lines.append(f'Total Expenses: Rs. {total_amount:.2f}')

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="expenses-report.pdf"'
    response.write(build_pdf_report(f'{request.user.username} Expense Report', lines))
    return response
