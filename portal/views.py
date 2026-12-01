import secrets, datetime, uuid
from django.conf import settings
from django.middleware.csrf import rotate_token
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse, FileResponse
from django.views.decorators.http import require_POST
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.forms import ModelForm
from .models import *
from .security import digest, limit, valid_totp, keyed
from .roster import parse
from .access import member_approved

GENERIC='입력 내용을 확인할 수 없습니다. 명부 오류·공용 번호·접속 곤란은 운영 관리자에게 문의하세요.'
def health(request): return JsonResponse({'status':'ok'})
def policy(request):
    from .access import policy_config
    return render(request, 'portal/policy.html', dict(policy_config(), operator_name=settings.OPERATOR_NAME, operator_contact=settings.OPERATOR_CONTACT))
def legacy_entry(request):
    # Retired member entry points do not inspect submitted personal information.
    return redirect('/')


login = legacy_entry
otp = legacy_entry


@require_POST
def logout(request):
    from .middleware import clear_member_session
    from .board_auth import clear_board_session
    clear_member_session(request)
    clear_board_session(request)
    rotate_token(request)
    return redirect('/')


def admin_mfa(request):
    if not request.user.is_authenticated or not request.user.is_staff: return redirect('/admin/login/')
    error=''
    if request.method=='POST':
        counter=valid_totp(request.POST.get('code',''),request.user.username) if limit('mfa:'+str(request.user.pk),5,300) else False
        if counter is not False and limit('totp:'+str(request.user.pk)+':'+str(counter),1,90):
            request.session['admin_mfa_until']=(timezone.now()+datetime.timedelta(minutes=15)).timestamp(); return redirect('/admin/')
        error='추가 인증을 확인할 수 없습니다. 관리자 TOTP 설정을 확인하세요.'
    return render(request,'portal/mfa.html',{'error':error})

def cases(request):
    from .reading_registry import reading_entries
    from django.db.models import Count
    counts = dict(CaseComment.objects.filter(hidden=False, deleted_at=None).values('reading_key').annotate(n=Count('pk')).values_list('reading_key', 'n')) if request.member else {}
    entries = reading_entries()
    for entry in entries: entry['count'] = counts.get(entry['key'], 0)
    from .landing import landing_context
    from .fundraising import fundraising_context
    from .business_number import business_number_context
    from .board_auth import board_member
    conversation_member = (
        request.member_board_enabled and not request.user.is_staff
        and bool(request.member or board_member(request))
    )
    return render(request, 'portal/cases.html', {
        **landing_context(entries),
        'fundraising': fundraising_context(),
        'business_number': business_number_context() if settings.SHOW_BUSINESS_NUMBER_CARD else None,
        'timeline_entries': entries,
        'conversation_member': conversation_member,
    })


def legacy_cases(request):
    from .reading_registry import legacy_reading_entries
    from django.db.models import Count
    counts=dict(CaseComment.objects.filter(hidden=False,deleted_at=None).values('reading_key').annotate(n=Count('pk')).values_list('reading_key','n')) if request.member else {}
    entries=legacy_reading_entries()
    for entry in entries: entry['count']=counts.get(entry['key'],0)
    return render(request,'portal/legacy_cases.html',{'entries':entries})


def case_detail(request, pk=None, key=None):
    if pk is not None and 1 <= pk <= 30:
        return redirect('fixed_case', key=f'E{pk:02}')
    from .discussions import detail_context
    return render(request, 'portal/reading_detail.html', detail_context(request, key))


def documents(request,pk,kind):
    doc=get_object_or_404(Document,pk=pk)
    if kind=='original':
        if not (request.user.is_authenticated and request.user.has_perm('portal.view_document') and request.session.get('admin_mfa_until',0)>timezone.now().timestamp()): return HttpResponseForbidden()
        file=doc.original
    elif kind=='reading' and not doc.internal_memo and doc.state=='published' and doc.redaction_checked and Case.objects.filter(Q(documents=doc)|Q(evidence_links__document=doc),state='published').exists(): file=doc.reading
    else: return HttpResponseForbidden()
    if not file or not file.storage.exists(file.name): return HttpResponse(status=404)
    extension='docx' if kind=='original' and doc.internal_memo else 'pdf'
    mime='application/vnd.openxmlformats-officedocument.wordprocessingml.document' if extension=='docx' else 'application/pdf'
    return FileResponse(file.open('rb'),as_attachment=True,filename=f'document-{doc.pk}.{extension}',content_type=mime)

def posts(request):
    qs=Post.objects.filter(hidden=False,deleted_at=None).select_related('member').order_by('-created_at', '-pk')
    q=request.GET.get('q','')[:200]
    if q: qs=qs.filter(Q(title__icontains=q)|Q(body__icontains=q))
    return render(request,'portal/posts.html',{'posts': Paginator(qs, 20).get_page(request.GET.get('page')), 'q': q})
def post_detail(request,pk):
    post=get_object_or_404(Post,pk=pk,hidden=False,deleted_at=None)
    return render(request,'portal/post.html',{'post': post, 'comments': post.comments.filter(hidden=False, deleted_at=None),
                        'comment_form': PostCommentForm()})


class PostCommentForm(ModelForm):
    class Meta:
        model = PostComment
        fields = ['body']
        labels = {'body': '댓글'}

    def clean_body(self):
        body = self.cleaned_data['body'].strip()
        if len(body) > 2000:
            from django.core.exceptions import ValidationError
            raise ValidationError('댓글은 2000자까지 입력할 수 있습니다.')
        return body


@require_POST
def post_comment_create(request, pk):
    post = get_object_or_404(Post, pk=pk, hidden=False, deleted_at=None)
    form = PostCommentForm(request.POST)
    if not form.is_valid():
        return render(request, 'portal/post.html', {
            'post': post, 'comments': post.comments.filter(hidden=False, deleted_at=None),
            'comment_form': form,
        }, status=400)
    if not limit('post-comment:' + str(request.member.pk), 20, 3600):
        return HttpResponse('작성 요청이 너무 많습니다.', status=429)
    comment = form.save(commit=False)
    comment.post = post
    comment.member = request.member
    comment.author_name = request.member.name
    comment.save()
    return redirect('post', pk=pk)


def owned_post_comment(request, pk, comment_pk):
    return get_object_or_404(
        PostComment, pk=comment_pk, post_id=pk, member=request.member,
        hidden=False, deleted_at=None, post__hidden=False, post__deleted_at=None,
    )


def post_comment_edit(request, pk, comment_pk):
    comment = owned_post_comment(request, pk, comment_pk)
    form = PostCommentForm(request.POST if request.method == 'POST' else None, instance=comment)
    if request.method == 'POST' and form.is_valid():
        PostComment.objects.filter(pk=comment.pk, hidden=False, deleted_at=None,
                                   post__hidden=False, post__deleted_at=None).update(
            body=form.cleaned_data['body'], updated_at=timezone.now())
        return redirect('post', pk=pk)
    return render(request, 'portal/post_form.html', {'form': form, 'title': '댓글 수정'})


@require_POST
def post_comment_delete(request, pk, comment_pk):
    comment = owned_post_comment(request, pk, comment_pk)
    PostComment.objects.filter(pk=comment.pk, deleted_at=None).update(deleted_at=timezone.now())
    return redirect('post', pk=pk)


class PostForm(ModelForm):
    class Meta: model=Post; fields=['title','body','case','reading_key']; labels={'title':'제목','body':'내용','case':'관련 사건'}
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs); self.fields['case'].queryset=Case.objects.filter(state='published')
def post_edit(request,pk=None):
    post=get_object_or_404(Post,pk=pk,member=request.member,hidden=False,deleted_at=None) if pk else None
    from .reading_registry import READING_KEYS
    selected=request.GET.get('reading_key','')
    form=PostForm(request.POST or None,instance=post,initial={'reading_key':selected if selected in READING_KEYS else ''})
    if request.method=='POST' and form.is_valid():
        if not limit('post:'+str(request.member.pk),20,3600): return HttpResponse('작성 요청이 너무 많습니다.',status=429)
        obj=form.save(commit=False)
        if post:
            old=Post.objects.get(pk=post.pk)
            Revision.objects.create(target=f'post:{post.pk}',actor=str(request.member.pk),body={'title':old.title,'body':old.body}); obj.edited=True
        else: obj.member=request.member; obj.author_name=request.member.name
        obj.save(); return redirect('post',pk=obj.pk)
    return render(request,'portal/post_form.html', {'form': form, 'title': '실명 게시글 작성·수정'})
@require_POST
def post_delete(request,pk):
    post=get_object_or_404(Post,pk=pk,member=request.member,deleted_at=None)
    post.deleted_at=timezone.now(); post.save(); return redirect('posts')
class RequestForm(ModelForm):
    class Meta: model=Request; fields=['kind','case','post','reading_key','comment','body']; labels={'kind':'유형','case':'관련 사건','post':'관련 게시글','body':'내용'}
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs); self.fields['case'].queryset=Case.objects.filter(state='published'); self.fields['post'].queryset=Post.objects.filter(hidden=False,deleted_at=None)
        self.fields['comment'].widget=__import__('django').forms.HiddenInput()
        self.fields['comment'].queryset=CaseComment.objects.all()
def requests_view(request):
    selected=Case.objects.filter(pk=request.GET.get('case'),state='published').first() if request.GET.get('case','').isdigit() else None
    from .reading_registry import READING_KEYS
    key=request.GET.get('reading_key','')
    key=key if key in READING_KEYS else ''
    cid=request.GET.get('comment','')
    comment=CaseComment.objects.filter(pk=int(cid),reading_key=key).first() if cid.isdigit() and len(cid)<19 else None
    form=RequestForm(request.POST or None,initial={'case':selected,'reading_key':key,'comment':comment,'kind':request.GET.get('kind','correction')})
    if request.method=='POST' and form.is_valid():
        if not limit('request:'+str(request.member.pk),20,3600): return HttpResponse(status=429)
        obj=form.save(commit=False); obj.member=request.member; obj.save(); return redirect('requests')
    return render(request,'portal/requests.html',{'form':form,'requests':Request.objects.filter(member=request.member).order_by('-created_at')})

def roster(request):
    if not request.user.has_perm('portal.change_member'): return HttpResponseForbidden()
    error=''; batch=None
    if request.method=='POST':
        if 'file' in request.FILES:
            try:
                rows,summary=parse(request.FILES['file']); batch=RosterBatch.objects.create(actor=request.user,rows=rows,summary=summary)
            except Exception: error='명부를 읽을 수 없습니다. XLSX 형식·시트·헤더·파일 크기를 확인하세요.'
        elif request.POST.get('batch'):
            with transaction.atomic():
                batch=get_object_or_404(RosterBatch,pk=request.POST['batch'],actor=request.user,applied=False,created_at__gt=timezone.now()-datetime.timedelta(hours=1))
                assignments=[]; seen=set()
                for row in batch.rows:
                    action=request.POST.get(f'action_{row["row"]}','skip')
                    if action=='skip': continue
                    if row['issue'] or row['duplicate'] or row['ambiguous']: error='문제 행은 수정 후 다시 업로드해야 합니다.'; break
                    if action=='new':
                        if row['existing'] or row['change_candidates']: error='변경 후보는 기존 ID 연결 또는 건너뛰기를 선택하세요.'; break
                        if Member.objects.filter(Q(name=row['name'])|Q(phone=row['phone'])).exists():
                            error='검토 후 일치 후보가 추가되었습니다. 다시 업로드하세요.'; break
                        member=Member(name=row['name'],phone=row['phone'])
                    else:
                        allowed={r['id'] for r in row['change_candidates']}|{row['existing']}
                        if action not in allowed or action in seen: error='연결 대상 확인이 필요합니다.'; break
                        member=get_object_or_404(Member,pk=action)
                        if row.get('baseline',{}).get(action)!=keyed(str(member.id)+':'+str(member.updated_at)):
                            error='검토 후 명부가 변경되었습니다. 다시 업로드하세요.'; break
                        seen.add(action)
                    assignments.append((row,member))
                if not error and request.POST.get('confirmed')=='yes':
                    for row,member in assignments:
                        member.name=row['name']; member.phone=row['phone']; member.save()
                    batch.applied=True; batch.save(); batch.rows=[]; batch.save(update_fields=['rows'])
                    Audit.objects.create(actor=str(request.user.pk),action='roster_apply',target=str(batch.pk),reason='명부 검토 확인; 누락 교인 자동 삭제 없음')
                    return redirect('/admin/portal/member/')
                if not error: error='검토 확인이 필요합니다.'
    return render(request,'portal/roster.html',{'batch':batch,'error':error})

def exception_issue(request):
    if not request.user.has_perm('portal.change_member'): return HttpResponseForbidden()
    token=''; error=''
    if request.method=='POST':
        try: member=Member.objects.filter(pk=uuid.UUID(request.POST.get('member','')),active=True).first()
        except ValueError: member=None
        reason=request.POST.get('reason','').strip()
        if member and member_approved(member) and reason and request.POST.get('confirmed')=='yes' and (not settings.DEV or member.synthetic):
            code=secrets.token_urlsafe(32)
            challenge=Challenge(member=member,version=member.session_version,expires_at=timezone.now()+datetime.timedelta(minutes=15),exception=True)
            challenge.digest=digest(str(challenge.id),code); challenge.save(); token=f'{challenge.id}:{code}'
            Audit.objects.create(actor=str(request.user.pk),action='exception_issue',target=str(member.pk),reason=reason)
        else: error='활성 교인 ID·별도 신원 확인·사유가 필요합니다.'
    return render(request,'portal/exception_issue.html',{'token':token,'error':error})
exception_login = legacy_entry
apply = legacy_entry


def comment_link(request, pk):
    comment=get_object_or_404(CaseComment, pk=pk)
    return redirect(f'/cases/material/{comment.reading_key}/#comment-{comment.pk}')
