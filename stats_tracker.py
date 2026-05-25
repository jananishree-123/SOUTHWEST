import time
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn

console = Console()

class StatsTracker:
    def __init__(self):
        self.start_time = time.time()
        self.end_time = None
        self.total_attempts = 0
        self.successes = 0
        self.failures = 0
        self.blocks = 0
        self.bugs = 0
        self.captured_fields = 0
        self.total_expected_fields = 0
        self.flights_found = 0
        self.ai_tokens_used = 0 # Placeholder if needed
        self.errors = []

    def log_attempt(self):
        self.total_attempts += 1

    def log_success(self, fields_count=0, expected_fields=0):
        self.successes += 1
        self.captured_fields += fields_count
        self.total_expected_fields += expected_fields

    def log_failure(self, error_msg=None):
        self.failures += 1
        if error_msg:
            self.errors.append(error_msg)
            self.bugs += 1

    def log_block(self):
        self.blocks += 1
        self.failures += 1

    def finish(self):
        self.end_time = time.time()

    @property
    def duration(self):
        if not self.end_time:
            return time.time() - self.start_time
        return self.end_time - self.start_time

    @property
    def success_rate(self):
        if self.total_attempts == 0: return 0
        return (self.successes / self.total_attempts) * 100

    @property
    def failure_rate(self):
        if self.total_attempts == 0: return 0
        return (self.failures / self.total_attempts) * 100

    @property
    def accuracy(self):
        if self.total_expected_fields == 0: return 100
        return (self.captured_fields / self.total_expected_fields) * 100

    def get_rating(self):
        sr = self.success_rate
        acc = self.accuracy
        if self.blocks > 0: sr -= 10
        
        score = (sr * 0.7) + (acc * 0.3)
        
        if score >= 95: return "[bold green]S+ (Godlike)[/bold green]"
        if score >= 90: return "[bold green]S (Elite)[/bold green]"
        if score >= 80: return "[bold blue]A (Excellent)[/bold blue]"
        if score >= 70: return "[bold yellow]B (Good)[/bold yellow]"
        if score >= 50: return "[bold orange3]C (Fair)[/bold orange3]"
        return "[bold red]F (Critical Failure)[/bold red]"

    def display_report(self):
        self.finish()
        
        table = Table(show_header=False, box=None, padding=(0, 2))
        table.add_row("[bold cyan]System Rating[/bold cyan]", self.get_rating())
        table.add_row("[bold white]Success Rate[/bold white]", f"[bold green]{self.success_rate:.1f}%[/bold green]")
        table.add_row("[bold white]Accuracy[/bold white]", f"[bold cyan]{self.accuracy:.1f}%[/bold cyan]")
        table.add_row("[bold white]Failure Rate[/bold white]", f"[bold red]{self.failure_rate:.1f}%[/bold red]")
        table.add_row("[bold white]Total Blocks[/bold white]", f"[bold yellow]{self.blocks}[/bold yellow]")
        table.add_row("[bold white]Known Bugs[/bold white]", f"[bold magenta]{self.bugs}[/bold magenta]")
        table.add_row("[bold white]Total Duration[/bold white]", f"{self.duration:.2f}s")
        table.add_row("[bold white]Flights Extracted[/bold white]", f"[bold green]{self.flights_found}[/bold green]")

        report_panel = Panel(
            table,
            title="[bold yellow]📊 FINAL EXTRACTION REPORT[/bold yellow]",
            subtitle="[dim]Scraper Intelligence Module v2.1[/dim]",
            border_style="bold blue",
            expand=False
        )
        
        console.print("\n")
        console.print(report_panel)
        
        if self.errors:
            error_table = Table(title="[bold red]Bugs Detected During Session[/bold red]", box=None)
            error_table.add_column("Index", style="dim")
            error_table.add_column("Error Description", style="red")
            for i, err in enumerate(self.errors[-5:]): # Show last 5
                error_table.add_row(str(i+1), str(err))
            console.print(error_table)
