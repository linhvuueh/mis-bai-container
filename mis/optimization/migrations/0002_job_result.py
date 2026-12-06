# Story 7.3 phần A: kết quả, đánh giá, lý do lỗi, thời điểm kết thúc của job tối ưu;
# thứ tự bước của gợi ý RESHUFFLE từ bộ tối ưu.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('optimization', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='optimizationjob',
            name='context',
            field=models.JSONField(default=dict, verbose_name='Dữ liệu nội bộ'),
        ),
        migrations.AddField(
            model_name='optimizationjob',
            name='evaluation',
            field=models.JSONField(blank=True, null=True, verbose_name='Đánh giá kết quả'),
        ),
        migrations.AddField(
            model_name='optimizationjob',
            name='fail_reason',
            field=models.CharField(blank=True, max_length=500, null=True, verbose_name='Lý do lỗi'),
        ),
        migrations.AddField(
            model_name='optimizationjob',
            name='finished_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Thời điểm kết thúc'),
        ),
        migrations.AddField(
            model_name='optimizationjob',
            name='result',
            field=models.JSONField(blank=True, null=True, verbose_name='Kết quả bộ tối ưu nộp'),
        ),
        migrations.AddField(
            model_name='optimizationjob',
            name='result_digest',
            field=models.CharField(blank=True, max_length=64, null=True, verbose_name='Băm kết quả'),
        ),
        migrations.AddField(
            model_name='optimizationjob',
            name='result_late',
            field=models.BooleanField(default=False, verbose_name='Kết quả về muộn'),
        ),
        migrations.AddField(
            model_name='placementsuggestion',
            name='seq',
            field=models.PositiveSmallIntegerField(blank=True, null=True, verbose_name='Thứ tự bước'),
        ),
    ]
