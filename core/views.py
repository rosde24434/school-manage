import json
import csv
import random
from datetime import datetime, timedelta
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.core.paginator import Paginator
from django.db.models import Q, Count, Sum
from django.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError
from .models import (
    SystemConfiguration, Class, Subject, Staff, Student, Fee, StudentFeePayment,
    Exam, Test, Quiz, Question, ExamAttempt, TestAttempt, QuizAttempt,
    StudentAnswer, ConnectedDevice
)
from .utils import DocumentParser, get_device_info, calculate_analytics


def is_admin(user):
    """Check if user is admin/superuser"""
    return user.is_authenticated and user.is_superuser


def is_staff_member(user):
    """Check if user is staff member"""
    return user.is_authenticated and hasattr(user, 'staff')


# ============================================================================
# STUDENT CBT PORTAL VIEWS
# ============================================================================

def student_portal(request):
    """Main student portal showing available assessments"""
    # Track connected device
    device_info = get_device_info(request)
    device, created = ConnectedDevice.objects.get_or_create(
        ip_address=device_info['ip_address'],
        defaults={
            'device_name': f"{device_info['device_type']} Device",
            'user_agent': device_info['user_agent']
        }
    )
    if not created:
        device.last_activity = timezone.now()
        device.is_active = True
        device.save()
    
    # Get system configuration
    config = SystemConfiguration.objects.first()
    if not config:
        config = SystemConfiguration.objects.create()
    
    # Get available assessments
    available_exams = Exam.objects.filter(is_available=True).order_by('-created_at')
    available_tests = Test.objects.filter(is_available=True).order_by('-created_at')
    available_quizzes = Quiz.objects.filter(is_available=True).order_by('-created_at')
    
    context = {
        'config': config,
        'available_exams': available_exams,
        'available_tests': available_tests,
        'available_quizzes': available_quizzes,
    }
    return render(request, 'core/student/portal.html', context)


def exam_login(request, exam_id):
    """Student login for specific exam"""
    exam = get_object_or_404(Exam, id=exam_id, is_available=True)
    
    if request.method == 'POST':
        candidate_number = request.POST.get('candidate_number')
        password = request.POST.get('password')
        
        try:
            student = Student.objects.get(
                student_id=candidate_number,
                password=password,
                is_active=True
            )
            
            # Check if student is assigned to this subject
            if not student.subjects.filter(id=exam.subject.id).exists():
                messages.error(request, 'You are not assigned to this subject.')
                return render(request, 'core/student/login.html', {'assessment': exam, 'type': 'exam'})
            
            # Check if student has already taken this exam
            if ExamAttempt.objects.filter(student=student, exam=exam).exists():
                messages.error(request, 'You have already taken this exam.')
                return render(request, 'core/student/login.html', {'assessment': exam, 'type': 'exam'})
            
            # Store student info in session
            request.session['student_id'] = student.id
            request.session['assessment_type'] = 'exam'
            request.session['assessment_id'] = exam.id
            
            return redirect('core:exam_dashboard', exam_id=exam.id)
            
        except Student.DoesNotExist:
            messages.error(request, 'Invalid candidate number or password.')
    
    return render(request, 'core/student/login.html', {'assessment': exam, 'type': 'exam'})


def test_login(request, test_id):
    """Student login for specific test"""
    test = get_object_or_404(Test, id=test_id, is_available=True)
    
    if request.method == 'POST':
        candidate_number = request.POST.get('candidate_number')
        password = request.POST.get('password')
        
        try:
            student = Student.objects.get(
                student_id=candidate_number,
                password=password,
                is_active=True
            )
            
            # Check if student is assigned to this subject
            if not student.subjects.filter(id=test.subject.id).exists():
                messages.error(request, 'You are not assigned to this subject.')
                return render(request, 'core/student/login.html', {'assessment': test, 'type': 'test'})
            
            # Check if student has already taken this test
            if TestAttempt.objects.filter(student=student, test=test).exists():
                messages.error(request, 'You have already taken this test.')
                return render(request, 'core/student/login.html', {'assessment': test, 'type': 'test'})
            
            # Store student info in session
            request.session['student_id'] = student.id
            request.session['assessment_type'] = 'test'
            request.session['assessment_id'] = test.id
            
            return redirect('core:test_dashboard', test_id=test.id)
            
        except Student.DoesNotExist:
            messages.error(request, 'Invalid candidate number or password.')
    
    return render(request, 'core/student/login.html', {'assessment': test, 'type': 'test'})


def quiz_login(request, quiz_id):
    """Student login for specific quiz"""
    quiz = get_object_or_404(Quiz, id=quiz_id, is_available=True)
    
    if request.method == 'POST':
        candidate_number = request.POST.get('candidate_number')
        password = request.POST.get('password')
        
        try:
            student = Student.objects.get(
                student_id=candidate_number,
                password=password,
                is_active=True
            )
            
            # Check if student is assigned to this subject
            if not student.subjects.filter(id=quiz.subject.id).exists():
                messages.error(request, 'You are not assigned to this subject.')
                return render(request, 'core/student/login.html', {'assessment': quiz, 'type': 'quiz'})
            
            # Check if student has already taken this quiz
            if QuizAttempt.objects.filter(student=student, quiz=quiz).exists():
                messages.error(request, 'You have already taken this quiz.')
                return render(request, 'core/student/login.html', {'assessment': quiz, 'type': 'quiz'})
            
            # Store student info in session
            request.session['student_id'] = student.id
            request.session['assessment_type'] = 'quiz'
            request.session['assessment_id'] = quiz.id
            
            return redirect('core:quiz_dashboard', quiz_id=quiz.id)
            
        except Student.DoesNotExist:
            messages.error(request, 'Invalid candidate number or password.')
    
    return render(request, 'core/student/login.html', {'assessment': quiz, 'type': 'quiz'})


def exam_dashboard(request, exam_id):
    """Pre-exam dashboard showing exam details"""
    if 'student_id' not in request.session:
        return redirect('core:exam_login', exam_id=exam_id)
    
    student = get_object_or_404(Student, id=request.session['student_id'])
    exam = get_object_or_404(Exam, id=exam_id)
    config = SystemConfiguration.objects.first()
    
    context = {
        'student': student,
        'exam': exam,
        'config': config,
        'assessment_type': 'Exam'
    }
    return render(request, 'core/student/dashboard.html', context)


def test_dashboard(request, test_id):
    """Pre-test dashboard showing test details"""
    if 'student_id' not in request.session:
        return redirect('core:test_login', test_id=test_id)
    
    student = get_object_or_404(Student, id=request.session['student_id'])
    test = get_object_or_404(Test, id=test_id)
    config = SystemConfiguration.objects.first()
    
    context = {
        'student': student,
        'test': test,
        'config': config,
        'assessment_type': 'Test'
    }
    return render(request, 'core/student/dashboard.html', context)


def quiz_dashboard(request, quiz_id):
    """Pre-quiz dashboard showing quiz details"""
    if 'student_id' not in request.session:
        return redirect('core:quiz_login', quiz_id=quiz_id)
    
    student = get_object_or_404(Student, id=request.session['student_id'])
    quiz = get_object_or_404(Quiz, id=quiz_id)
    config = SystemConfiguration.objects.first()
    
    context = {
        'student': student,
        'quiz': quiz,
        'config': config,
        'assessment_type': 'Quiz'
    }
    return render(request, 'core/student/dashboard.html', context)


def start_exam(request, exam_id):
    """Start exam and create attempt"""
    if 'student_id' not in request.session:
        return redirect('core:exam_login', exam_id=exam_id)
    
    student = get_object_or_404(Student, id=request.session['student_id'])
    exam = get_object_or_404(Exam, id=exam_id)
    
    # Check if exam is active
    if not exam.is_active:
        messages.error(request, 'This exam is not currently active.')
        return redirect('core:exam_dashboard', exam_id=exam_id)
    
    # Create exam attempt
    attempt, created = ExamAttempt.objects.get_or_create(
        student=student,
        exam=exam,
        defaults={
            'total_questions': exam.total_questions_needed,
            'start_time': timezone.now()
        }
    )
    
    if not created and attempt.is_completed:
        messages.error(request, 'You have already completed this exam.')
        return redirect('core:student_portal')
    
    return redirect('core:take_exam', attempt_id=attempt.id)


def start_test(request, test_id):
    """Start test and create attempt"""
    if 'student_id' not in request.session:
        return redirect('core:test_login', test_id=test_id)
    
    student = get_object_or_404(Student, id=request.session['student_id'])
    test = get_object_or_404(Test, id=test_id)
    
    # Check if test is active
    if not test.is_active:
        messages.error(request, 'This test is not currently active.')
        return redirect('core:test_dashboard', test_id=test_id)
    
    # Create test attempt
    attempt, created = TestAttempt.objects.get_or_create(
        student=student,
        test=test,
        defaults={
            'total_questions': test.total_questions_needed,
            'start_time': timezone.now()
        }
    )
    
    if not created and attempt.is_completed:
        messages.error(request, 'You have already completed this test.')
        return redirect('core:student_portal')
    
    return redirect('core:take_test', attempt_id=attempt.id)


def start_quiz(request, quiz_id):
    """Start quiz and create attempt"""
    if 'student_id' not in request.session:
        return redirect('core:quiz_login', quiz_id=quiz_id)
    
    student = get_object_or_404(Student, id=request.session['student_id'])
    quiz = get_object_or_404(Quiz, id=quiz_id)
    
    # Check if quiz is active
    if not quiz.is_active:
        messages.error(request, 'This quiz is not currently active.')
        return redirect('core:quiz_dashboard', quiz_id=quiz_id)
    
    # Create quiz attempt
    attempt, created = QuizAttempt.objects.get_or_create(
        student=student,
        quiz=quiz,
        defaults={
            'total_questions': quiz.total_questions_needed,
            'start_time': timezone.now()
        }
    )
    
    if not created and attempt.is_completed:
        messages.error(request, 'You have already completed this quiz.')
        return redirect('core:student_portal')
    
    return redirect('core:take_quiz', attempt_id=attempt.id)


def take_exam(request, attempt_id):
    """Live exam interface"""
    attempt = get_object_or_404(ExamAttempt, id=attempt_id)
    
    if 'student_id' not in request.session or request.session['student_id'] != attempt.student.id:
        return redirect('core:student_portal')
    
    if attempt.is_completed:
        messages.info(request, 'You have already completed this exam.')
        return redirect('core:student_portal')
    
    # Get questions for this exam (shuffled)
    all_questions = list(Question.objects.filter(exam=attempt.exam).order_by('question_number'))
    
    # Shuffle and select required number of questions
    if len(all_questions) > attempt.exam.total_questions_needed:
        selected_questions = random.sample(all_questions, attempt.exam.total_questions_needed)
        selected_questions.sort(key=lambda x: x.question_number)
    else:
        selected_questions = all_questions
    
    # Get current question (default to first)
    current_question_num = int(request.GET.get('q', 1))
    if current_question_num < 1 or current_question_num > len(selected_questions):
        current_question_num = 1
    
    current_question = selected_questions[current_question_num - 1]
    
    # Get student's previous answers
    student_answers = {}
    for answer in StudentAnswer.objects.filter(exam_attempt=attempt):
        student_answers[answer.question.id] = {
            'selected_answer': answer.selected_answer,
            'is_marked_for_review': answer.is_marked_for_review
        }
    
    # Calculate time remaining
    elapsed_time = timezone.now() - attempt.start_time
    total_duration = timedelta(minutes=attempt.exam.duration_minutes)
    time_remaining = total_duration - elapsed_time
    
    if time_remaining.total_seconds() <= 0:
        # Time's up, auto-submit
        return redirect('core:submit_assessment')
    
    context = {
        'attempt': attempt,
        'current_question': current_question,
        'current_question_num': current_question_num,
        'total_questions': len(selected_questions),
        'questions': selected_questions,
        'student_answers': student_answers,
        'time_remaining_seconds': int(time_remaining.total_seconds()),
        'assessment_type': 'exam'
    }
    
    return render(request, 'core/student/take_assessment.html', context)


def take_test(request, attempt_id):
    """Live test interface"""
    attempt = get_object_or_404(TestAttempt, id=attempt_id)
    
    if 'student_id' not in request.session or request.session['student_id'] != attempt.student.id:
        return redirect('core:student_portal')
    
    if attempt.is_completed:
        messages.info(request, 'You have already completed this test.')
        return redirect('core:student_portal')
    
    # Get questions for this test (shuffled)
    all_questions = list(Question.objects.filter(test=attempt.test).order_by('question_number'))
    
    # Shuffle and select required number of questions
    if len(all_questions) > attempt.test.total_questions_needed:
        selected_questions = random.sample(all_questions, attempt.test.total_questions_needed)
        selected_questions.sort(key=lambda x: x.question_number)
    else:
        selected_questions = all_questions
    
    # Get current question (default to first)
    current_question_num = int(request.GET.get('q', 1))
    if current_question_num < 1 or current_question_num > len(selected_questions):
        current_question_num = 1
    
    current_question = selected_questions[current_question_num - 1]
    
    # Get student's previous answers
    student_answers = {}
    for answer in StudentAnswer.objects.filter(test_attempt=attempt):
        student_answers[answer.question.id] = {
            'selected_answer': answer.selected_answer,
            'is_marked_for_review': answer.is_marked_for_review
        }
    
    # Calculate time remaining
    elapsed_time = timezone.now() - attempt.start_time
    total_duration = timedelta(minutes=attempt.test.duration_minutes)
    time_remaining = total_duration - elapsed_time
    
    if time_remaining.total_seconds() <= 0:
        # Time's up, auto-submit
        return redirect('core:submit_assessment')
    
    context = {
        'attempt': attempt,
        'current_question': current_question,
        'current_question_num': current_question_num,
        'total_questions': len(selected_questions),
        'questions': selected_questions,
        'student_answers': student_answers,
        'time_remaining_seconds': int(time_remaining.total_seconds()),
        'assessment_type': 'test'
    }
    
    return render(request, 'core/student/take_assessment.html', context)


def take_quiz(request, quiz_id):
    """Live quiz interface"""
    attempt = get_object_or_404(QuizAttempt, id=quiz_id)
    
    if 'student_id' not in request.session or request.session['student_id'] != attempt.student.id:
        return redirect('core:student_portal')
    
    if attempt.is_completed:
        messages.info(request, 'You have already completed this quiz.')
        return redirect('core:student_portal')
    
    # Get questions for this quiz (shuffled)
    all_questions = list(Question.objects.filter(quiz=attempt.quiz).order_by('question_number'))
    
    # Shuffle and select required number of questions
    if len(all_questions) > attempt.quiz.total_questions_needed:
        selected_questions = random.sample(all_questions, attempt.quiz.total_questions_needed)
        selected_questions.sort(key=lambda x: x.question_number)
    else:
        selected_questions = all_questions
    
    # Get current question (default to first)
    current_question_num = int(request.GET.get('q', 1))
    if current_question_num < 1 or current_question_num > len(selected_questions):
        current_question_num = 1
    
    current_question = selected_questions[current_question_num - 1]
    
    # Get student's previous answers
    student_answers = {}
    for answer in StudentAnswer.objects.filter(quiz_attempt=attempt):
        student_answers[answer.question.id] = {
            'selected_answer': answer.selected_answer,
            'is_marked_for_review': answer.is_marked_for_review
        }
    
    # Calculate time remaining
    elapsed_time = timezone.now() - attempt.start_time
    total_duration = timedelta(minutes=attempt.quiz.duration_minutes)
    time_remaining = total_duration - elapsed_time
    
    if time_remaining.total_seconds() <= 0:
        # Time's up, auto-submit
        return redirect('core:submit_assessment')
    
    context = {
        'attempt': attempt,
        'current_question': current_question,
        'current_question_num': current_question_num,
        'total_questions': len(selected_questions),
        'questions': selected_questions,
        'student_answers': student_answers,
        'time_remaining_seconds': int(time_remaining.total_seconds()),
        'assessment_type': 'quiz'
    }
    
    return render(request, 'core/student/take_assessment.html', context)


@csrf_exempt
@require_POST
def submit_answer(request):
    """Submit answer for a question via AJAX"""
    if 'student_id' not in request.session:
        return JsonResponse({'success': False, 'error': 'Not authenticated'})
    
    try:
        data = json.loads(request.body)
        question_id = data.get('question_id')
        selected_answer = data.get('selected_answer')
        is_marked_for_review = data.get('is_marked_for_review', False)
        assessment_type = data.get('assessment_type')
        attempt_id = data.get('attempt_id')
        
        question = get_object_or_404(Question, id=question_id)
        
        # Get the appropriate attempt
        if assessment_type == 'exam':
            attempt = get_object_or_404(ExamAttempt, id=attempt_id)
            student_answer, created = StudentAnswer.objects.get_or_create(
                exam_attempt=attempt,
                question=question,
                defaults={
                    'assessment_type': 'EXAM',
                    'selected_answer': selected_answer,
                    'is_marked_for_review': is_marked_for_review
                }
            )
        elif assessment_type == 'test':
            attempt = get_object_or_404(TestAttempt, id=attempt_id)
            student_answer, created = StudentAnswer.objects.get_or_create(
                test_attempt=attempt,
                question=question,
                defaults={
                    'assessment_type': 'TEST',
                    'selected_answer': selected_answer,
                    'is_marked_for_review': is_marked_for_review
                }
            )
        elif assessment_type == 'quiz':
            attempt = get_object_or_404(QuizAttempt, id=attempt_id)
            student_answer, created = StudentAnswer.objects.get_or_create(
                quiz_attempt=attempt,
                question=question,
                defaults={
                    'assessment_type': 'QUIZ',
                    'selected_answer': selected_answer,
                    'is_marked_for_review': is_marked_for_review
                }
            )
        
        if not created:
            student_answer.selected_answer = selected_answer
            student_answer.is_marked_for_review = is_marked_for_review
            student_answer.save()
        
        return JsonResponse({'success': True})
        
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


@csrf_exempt
@require_POST
def submit_assessment(request):
    """Submit entire assessment"""
    if 'student_id' not in request.session:
        return redirect('core:student_portal')
    
    assessment_type = request.session.get('assessment_type')
    assessment_id = request.session.get('assessment_id')
    student_id = request.session.get('student_id')
    
    student = get_object_or_404(Student, id=student_id)
    
    if assessment_type == 'exam':
        exam = get_object_or_404(Exam, id=assessment_id)
        attempt = get_object_or_404(ExamAttempt, student=student, exam=exam)
        
        # Calculate score
        correct_answers = StudentAnswer.objects.filter(
            exam_attempt=attempt,
            is_correct=True
        ).count()
        
        attempt.correct_answers = correct_answers
        attempt.end_time = timezone.now()
        attempt.is_completed = True
        attempt.calculate_score()
        
    elif assessment_type == 'test':
        test = get_object_or_404(Test, id=assessment_id)
        attempt = get_object_or_404(TestAttempt, student=student, test=test)
        
        # Calculate score
        correct_answers = StudentAnswer.objects.filter(
            test_attempt=attempt,
            is_correct=True
        ).count()
        
        attempt.correct_answers = correct_answers
        attempt.end_time = timezone.now()
        attempt.is_completed = True
        attempt.calculate_score()
        
    elif assessment_type == 'quiz':
        quiz = get_object_or_404(Quiz, id=assessment_id)
        attempt = get_object_or_404(QuizAttempt, student=student, quiz=quiz)
        
        # Calculate score
        correct_answers = StudentAnswer.objects.filter(
            quiz_attempt=attempt,
            is_correct=True
        ).count()
        
        attempt.correct_answers = correct_answers
        attempt.end_time = timezone.now()
        attempt.is_completed = True
        attempt.calculate_score()
    
    # Clear session
    request.session.flush()
    
    messages.success(request, f'Your {assessment_type} has been submitted successfully!')
    return redirect('core:student_portal')


def student_logout(request):
    """Student logout"""
    request.session.flush()
    return redirect('core:student_portal')


# ============================================================================
# STAFF VIEWS
# ============================================================================

def staff_login(request):
    """Staff login page"""
    if request.method == 'POST':
        registration_id = request.POST.get('registration_id')
        password = request.POST.get('password')
        
        try:
            staff = Staff.objects.get(registration_id=registration_id, is_active=True)
            user = authenticate(request, username=staff.user.username, password=password)
            
            if user:
                login(request, user)
                return redirect('core:staff_dashboard')
            else:
                messages.error(request, 'Invalid credentials.')
                
        except Staff.DoesNotExist:
            messages.error(request, 'Invalid registration ID.')
    
    context = {
        'config': SystemConfiguration.objects.first(),
    }
    
    return render(request, 'core/staff/login.html', context)


@login_required
@user_passes_test(is_staff_member)
def staff_dashboard(request):
    """Staff dashboard"""
    if not hasattr(request.user, 'staff'):
        return redirect('core:staff_login')
    
    staff = request.user.staff
    
    stats = {
        'total_students': Student.objects.filter(is_active=True).count(),
        'total_subjects': Subject.objects.filter(is_active=True).count(),
        'active_assessments': Exam.objects.filter(is_available=True).count() + Test.objects.filter(is_available=True).count(),
        'recent_results': 0,  # Implement based on your needs
    }
    
    # Mock recent activities
    recent_activities = [
        {
            'title': 'System Login',
            'description': 'Logged into staff portal',
            'timestamp': timezone.now(),
        }
    ]
    
    context = {
        'staff': staff,
        'stats': stats,
        'recent_activities': recent_activities,
        'config': SystemConfiguration.objects.first(),
        'current_date': timezone.now(),
    }
    
    return render(request, 'core/staff/dashboard.html', context)


def staff_logout(request):
    """Staff logout"""
    logout(request)
    return redirect('core:staff_login')


# ============================================================================
# ADMIN VIEWS
# ============================================================================

def admin_login(request):
    """Admin login page"""
    if request.user.is_authenticated and request.user.is_superuser:
        return redirect('core:admin_dashboard')
    
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        
        user = authenticate(request, username=username, password=password)
        if user and user.is_superuser:
            login(request, user)
            return redirect('core:admin_dashboard')
        else:
            messages.error(request, 'Invalid credentials or insufficient permissions.')
    
    return render(request, 'core/admin/admin_login.html')


def admin_logout(request):
    """Admin logout"""
    logout(request)
    messages.success(request, 'You have been logged out successfully.')
    return redirect('core:admin_login')


def admin_dashboard(request):
    """Admin dashboard with analytics"""
    if not request.user.is_authenticated or not request.user.is_superuser:
        return redirect('core:admin_login')
    
    config = SystemConfiguration.objects.first()
    if not config:
        config = SystemConfiguration.objects.create()
    
    # Get basic counts
    total_students = Student.objects.filter(is_active=True).count()
    inactive_students = Student.objects.filter(is_active=False).count()
    total_subjects = Subject.objects.filter(is_active=True).count()
    total_exams = Exam.objects.count()
    total_tests = Test.objects.count()
    total_quizzes = Quiz.objects.count()
    
    # Get analytics
    analytics = calculate_analytics()
    
    context = {
        'config': config,
        'total_students': total_students,
        'inactive_students': inactive_students,
        'total_subjects': total_subjects,
        'total_exams': total_exams,
        'total_tests': total_tests,
        'total_quizzes': total_quizzes,
        'analytics': analytics,
    }
    return render(request, 'core/admin/dashboard.html', context)


# Placeholder views for other admin functions
@login_required
@user_passes_test(is_admin)
def students_list(request):
    """Students management page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    # Get sorting parameter
    sort_by = request.GET.get('sort', 'name')
    if sort_by not in ['name', 'student_id', 'date_admitted']:
        sort_by = 'name'
    
    # Get all students with sorting
    students = Student.objects.all().order_by(sort_by)
    
    # Apply search filter
    search = request.GET.get('search')
    if search:
        students = students.filter(
            Q(name__icontains=search) | Q(student_id__icontains=search)
        )
    
    # Apply class filter
    class_filter = request.GET.get('class')
    if class_filter:
        students = students.filter(current_class__name=class_filter)
    
    # Pagination
    paginator = Paginator(students, 20)
    page_number = request.GET.get('page')
    students = paginator.get_page(page_number)
    
    # Get statistics
    stats = {
        'enrolled_count': Student.objects.filter(is_active=True).count(),
        'inactive_count': Student.objects.filter(is_active=False).count(),
    }
    
    context = {
        'students': students,
        'classes': Class.objects.filter(is_active=True),
        'stats': stats,
        'config': SystemConfiguration.objects.first(),
    }
    
    return render(request, 'core/admin/students_list.html', context)


@login_required
@user_passes_test(is_admin)
def add_student(request):
    """Add new student"""
    if request.method == 'POST':
        try:
            name = request.POST.get('name')
            date_admitted = request.POST.get('date_admitted')
            class_admitted_to_id = request.POST.get('class_admitted_to')
            current_class_id = request.POST.get('current_class')
            profile_picture = request.FILES.get('profile_picture')
            
            # Validate required fields
            if not all([name, date_admitted, class_admitted_to_id, current_class_id]):
                messages.error(request, 'All fields are required.')
                return redirect('core:students_list')
            
            # Get class objects
            class_admitted_to = get_object_or_404(Class, id=class_admitted_to_id)
            current_class = get_object_or_404(Class, id=current_class_id)
            
            # Create student
            student = Student.objects.create(
                name=name,
                date_admitted=date_admitted,
                class_admitted_to=class_admitted_to,
                current_class=current_class,
                profile_picture=profile_picture,
                is_active=True
            )
            
            # Auto-assign subjects for current class
            class_subjects = Subject.objects.filter(class_offering=current_class, is_active=True)
            student.subjects.set(class_subjects)
            
            messages.success(request, f'Student {name} created successfully with ID: {student.student_id}')
            
        except Exception as e:
            messages.error(request, f'Error creating student: {str(e)}')
    
    return redirect('core:students_list')


@login_required
@user_passes_test(is_admin)
def update_student(request):
    """Update student"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def deactivate_student(request):
    """Deactivate student"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def assign_student_subject(request):
    """Assign subject to student"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def classes_list(request):
    """Classes management page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    # Get all classes with student and subject counts
    classes = []
    for class_obj in Class.objects.all():
        student_count = Student.objects.filter(current_class=class_obj, is_active=True).count()
        subject_count = Subject.objects.filter(class_offering=class_obj, is_active=True).count()
        
        classes.append({
            'id': class_obj.id,
            'name': class_obj.name,
            'is_active': class_obj.is_active,
            'student_count': student_count,
            'subject_count': subject_count,
        })
    
    # Get statistics
    stats = {
        'active_count': Class.objects.filter(is_active=True).count(),
        'inactive_count': Class.objects.filter(is_active=False).count(),
        'total_students': Student.objects.filter(is_active=True).count(),
    }
    
    context = {
        'classes': classes,
        'stats': stats,
        'config': SystemConfiguration.objects.first(),
    }
    
    return render(request, 'core/admin/classes_list.html', context)


@login_required
@user_passes_test(is_admin)
def class_detail(request, class_id):
    """Class detail page"""
    try:
        class_obj = get_object_or_404(Class, id=class_id)
        students = Student.objects.filter(current_class=class_obj).order_by('name')
        subjects = Subject.objects.filter(class_offering=class_obj, is_active=True)
        
        return JsonResponse({
            'success': True,
            'class': {
                'id': class_obj.id,
                'name': class_obj.name,
                'is_active': class_obj.is_active,
            },
            'students': [
                {
                    'id': student.id,
                    'name': student.name,
                    'student_id': student.student_id,
                    'is_active': student.is_active,
                }
                for student in students
            ],
            'subjects': [
                {
                    'id': subject.id,
                    'name': subject.name,
                    'code': subject.code,
                }
                for subject in subjects
            ]
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


@login_required
@user_passes_test(is_admin)
def toggle_class_status(request, class_id):
    """Toggle class active status"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def subjects_list(request):
    """Subjects management page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    # Get all subjects with student counts
    subjects = []
    for subject in Subject.objects.all().select_related('class_offering'):
        student_count = subject.enrolled_students.filter(is_active=True).count()
        subjects.append({
            'id': subject.id,
            'name': subject.name,
            'code': subject.code,
            'class_offering': subject.class_offering,
            'is_active': subject.is_active,
            'student_count': student_count,
        })
    
    # Get statistics
    stats = {
        'all_count': Subject.objects.count(),
        'active_count': Subject.objects.filter(is_active=True).count(),
        'inactive_count': Subject.objects.filter(is_active=False).count(),
    }
    
    context = {
        'subjects': subjects,
        'classes': Class.objects.filter(is_active=True),
        'stats': stats,
        'config': SystemConfiguration.objects.first(),
    }
    
    return render(request, 'core/admin/subjects_list.html', context)


@login_required
@user_passes_test(is_admin)
def add_subject(request):
    """Add new subject"""
    if request.method == 'POST':
        try:
            name = request.POST.get('name')
            code = request.POST.get('code')
            class_offering_id = request.POST.get('class_offering')
            
            # Validate required fields
            if not all([name, code, class_offering_id]):
                messages.error(request, 'All fields are required.')
                return redirect('core:subjects_list')
            
            # Check if subject code already exists
            if Subject.objects.filter(code=code).exists():
                messages.error(request, f'Subject with code {code} already exists.')
                return redirect('core:subjects_list')
            
            # Get class object
            class_offering = get_object_or_404(Class, id=class_offering_id)
            
            # Create subject
            subject = Subject.objects.create(
                name=name,
                code=code,
                class_offering=class_offering,
                is_active=True
            )
            
            # Auto-assign to all students in the class
            students_in_class = Student.objects.filter(current_class=class_offering, is_active=True)
            subject.students.set(students_in_class)
            
            messages.success(request, f'Subject {name} created successfully and assigned to {students_in_class.count()} students.')
            
        except Exception as e:
            messages.error(request, f'Error creating subject: {str(e)}')
    
    return redirect('core:subjects_list')


@login_required
@user_passes_test(is_admin)
def edit_subject(request, subject_id):
    """Edit subject"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def delete_subject(request, subject_id):
    """Delete subject"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def exams_list(request):
    """Exams management page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    exams = Exam.objects.all().select_related('subject', 'subject__class_offering')
    
    stats = {
        'all_count': exams.count(),
        'upcoming_count': exams.filter(is_available=True).count(),
        'available_count': exams.filter(is_available=True).count(),
    }
    
    context = {
        'exams': exams,
        'classes': Class.objects.filter(is_active=True),
        'stats': stats,
        'config': SystemConfiguration.objects.first(),
        'current_year': timezone.now().year,
    }
    
    return render(request, 'core/admin/exams_list.html', context)


@login_required
@user_passes_test(is_admin)
def add_exam(request):
    """Add new exam"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def edit_exam(request, exam_id):
    """Edit exam"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def delete_exam(request, exam_id):
    """Delete exam"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def preview_exam(request, exam_id):
    """Preview exam"""
    return render(request, 'core/admin/preview_exam.html')


@login_required
@user_passes_test(is_admin)
def tests_list(request):
    """Tests management page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    tests = Test.objects.all().select_related('subject', 'subject__class_offering')
    
    stats = {
        'all_count': tests.count(),
        'available_count': tests.filter(is_available=True).count(),
        'completed_count': TestAttempt.objects.filter(is_completed=True).count(),
    }
    
    context = {
        'tests': tests,
        'classes': Class.objects.filter(is_active=True),
        'stats': stats,
        'config': SystemConfiguration.objects.first(),
        'current_year': timezone.now().year,
    }
    
    return render(request, 'core/admin/tests_list.html', context)


@login_required
@user_passes_test(is_admin)
def add_test(request):
    """Add new test"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def edit_test(request, test_id):
    """Edit test"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def delete_test(request, test_id):
    """Delete test"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def preview_test(request, test_id):
    """Preview test"""
    return render(request, 'core/admin/preview_test.html')


@login_required
@user_passes_test(is_admin)
def quizzes_list(request):
    """Quizzes management page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    quizzes = Quiz.objects.all().select_related('subject', 'subject__class_offering')
    
    stats = {
        'all_count': quizzes.count(),
        'available_count': quizzes.filter(is_available=True).count(),
        'completed_count': QuizAttempt.objects.filter(is_completed=True).count(),
    }
    
    context = {
        'quizzes': quizzes,
        'classes': Class.objects.filter(is_active=True),
        'stats': stats,
        'config': SystemConfiguration.objects.first(),
        'current_year': timezone.now().year,
    }
    
    return render(request, 'core/admin/quizzes_list.html', context)


@login_required
@user_passes_test(is_admin)
def add_quiz(request):
    """Add new quiz"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def edit_quiz(request, quiz_id):
    """Edit quiz"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def delete_quiz(request, quiz_id):
    """Delete quiz"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def preview_quiz(request, quiz_id):
    """Preview quiz"""
    return render(request, 'core/admin/preview_quiz.html')


@login_required
@user_passes_test(is_admin)
def finance_dashboard(request):
    """Finance management page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    students = Student.objects.filter(is_active=True).select_related('current_class')
    total_fees = Fee.objects.filter(is_active=True).aggregate(total=models.Sum('amount'))['total'] or 0
    
    # Calculate payment statistics
    paid_students = 0
    unpaid_students = 0
    
    for student in students:
        # Simple logic - you might want to implement more complex payment tracking
        student.payment_status = 'paid' if student.id % 2 == 0 else 'unpaid'  # Mock data
        student.total_fees = total_fees
        
        if student.payment_status == 'paid':
            paid_students += 1
        else:
            unpaid_students += 1
    
    collection_rate = (paid_students / len(students) * 100) if students else 0
    
    stats = {
        'total_fees': total_fees,
        'paid_students': paid_students,
        'unpaid_students': unpaid_students,
        'collection_rate': round(collection_rate, 1),
    }
    
    context = {
        'students': students,
        'classes': Class.objects.filter(is_active=True),
        'stats': stats,
        'config': SystemConfiguration.objects.first(),
    }
    
    return render(request, 'core/admin/finance_dashboard.html', context)


@login_required
@user_passes_test(is_admin)
def manage_fees(request):
    """Manage fees"""
    return render(request, 'core/admin/manage_fees.html')


@login_required
@user_passes_test(is_admin)
def add_fee(request):
    """Add new fee"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def edit_fee(request, fee_id):
    """Edit fee"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def delete_fee(request, fee_id):
    """Delete fee"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def student_payments(request, student_id):
    """Student payment details"""
    return render(request, 'core/admin/student_payments.html')


@login_required
@user_passes_test(is_admin)
def update_payment_status(request, student_id):
    """Update payment status"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def results_dashboard(request):
    """Results management page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    # Get filter parameters
    class_filter = request.GET.get('class')
    subject_filter = request.GET.get('subject')
    year_filter = request.GET.get('year')
    type_filter = request.GET.get('type')
    
    # Build results queryset (mock data for now)
    results = []
    
    # Get filter options
    classes = Class.objects.filter(is_active=True)
    subjects = Subject.objects.filter(is_active=True)
    years = [timezone.now().year - i for i in range(5)]  # Last 5 years
    
    context = {
        'results': results,
        'classes': classes,
        'subjects': subjects,
        'years': years,
        'config': SystemConfiguration.objects.first(),
    }
    
    return render(request, 'core/admin/results_dashboard.html', context)


@login_required
@user_passes_test(is_admin)
def export_results(request):
    """Export results to CSV"""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="results.csv"'
    
    writer = csv.writer(response)
    writer.writerow(['Student Name', 'Student ID', 'Subject', 'Assessment', 'Score', 'Grade'])
    
    return response


@login_required
@user_passes_test(is_admin)
def configurations(request):
    """System configurations page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    config = SystemConfiguration.objects.first()
    if not config:
        config = SystemConfiguration.objects.create()
    
    fees = Fee.objects.all()
    
    context = {
        'config': config,
        'fees': fees,
    }
    
    return render(request, 'core/admin/configurations.html', context)


@login_required
@user_passes_test(is_admin)
def update_configuration(request):
    """Update system configuration"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def settings_dashboard(request):
    """Settings page"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    import sys
    import django
    import platform
    from datetime import datetime
    
    # Mock settings data
    settings_data = {
        'session_timeout': 30,
        'password_policy': 'medium',
        'force_https': False,
        'smtp_server': '',
        'smtp_port': 587,
        'email_username': '',
        'use_tls': True,
        'backup_frequency': 'weekly',
        'backup_retention': 30,
    }
    
    system_info = {
        'django_version': django.get_version(),
        'python_version': platform.python_version(),
        'database_info': 'SQLite',
        'server_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'uptime': '2 days, 5 hours',
    }
    
    context = {
        'settings': type('Settings', (), settings_data)(),
        'config': SystemConfiguration.objects.first(),
        **system_info,
    }
    
    return render(request, 'core/admin/settings_dashboard.html', context)


@login_required
@user_passes_test(is_admin)
def exam_control(request):
    """Exam control center (START)"""
    if not request.user.is_superuser:
        return redirect('admin:login')
    
    # Get server IP (you might want to make this configurable)
    import socket
    hostname = socket.gethostname()
    server_ip = socket.gethostbyname(hostname)
    
    # Get connected devices
    connected_devices = ConnectedDevice.objects.filter(is_active=True)
    
    # Get configuration
    config = SystemConfiguration.objects.first()
    max_connections = getattr(config, 'max_connections', 50) if config else 50
    
    # Get all assessments with their details
    exams = []
    for exam in Exam.objects.all().select_related('subject', 'subject__class_offering'):
        exams.append({
            'id': exam.id,
            'name': exam.name,
            'class_name': exam.subject.class_offering.name,
            'subject_name': exam.subject.name,
            'duration_minutes': exam.duration_minutes,
            'total_questions_needed': exam.total_questions_needed,
            'is_available': exam.is_available,
        })
    
    tests = []
    for test in Test.objects.all().select_related('subject', 'subject__class_offering'):
        tests.append({
            'id': test.id,
            'name': test.name,
            'class_name': test.subject.class_offering.name,
            'subject_name': test.subject.name,
            'duration_minutes': test.duration_minutes,
            'total_questions_needed': test.total_questions_needed,
            'is_available': test.is_available,
        })
    
    quizzes = []
    for quiz in Quiz.objects.all().select_related('subject', 'subject__class_offering'):
        quizzes.append({
            'id': quiz.id,
            'name': quiz.name,
            'class_name': quiz.subject.class_offering.name,
            'subject_name': quiz.subject.name,
            'duration_minutes': quiz.duration_minutes,
            'total_questions_needed': quiz.total_questions_needed,
            'is_available': quiz.is_available,
        })
    
    context = {
        'server_ip': server_ip,
        'connected_devices': connected_devices,
        'max_connections': max_connections,
        'exams': exams,
        'tests': tests,
        'quizzes': quizzes,
        'config': config,
    }
    
    return render(request, 'core/admin/exam_control.html', context)


@login_required
@user_passes_test(is_admin)
def toggle_assessment_availability(request):
    """Toggle assessment availability"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def control_assessment(request):
    """Control assessment (start/pause/stop)"""
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
def connected_devices(request):
    """View connected devices"""
    return render(request, 'core/admin/connected_devices.html')


# AJAX endpoints
def get_subjects_by_class(request):
    class_id = request.GET.get('class_id')
    if not class_id:
        return JsonResponse({'subjects': []})
    
    subjects = Subject.objects.filter(class_offering_id=class_id, is_active=True)
    data = [{'id': s.id, 'name': s.name} for s in subjects]
    return JsonResponse({'subjects': data})

def search_students(request):
    """Search students"""
    return JsonResponse({'students': []})


def get_student_details(request):
    """Get student details"""
    student_id = request.GET.get('student_id')
    if not student_id:
        return JsonResponse({'success': False, 'error': 'Student ID is required'})
    
    try:
        student = Student.objects.get(student_id=student_id)
        return JsonResponse({
            'success': True,
            'student': {
                'id': student.id,
                'name': student.name,
                'student_id': student.student_id,
                'current_class_id': student.current_class.id,
                'current_class_name': student.current_class.name,
                'date_admitted': student.date_admitted.strftime('%Y-%m-%d'),
                'is_active': student.is_active,
            }
        })
    except Student.DoesNotExist:
        return JsonResponse({'success': False, 'error': 'Student not found'})


def check_exam_status(request):
    """Check exam status for live updates"""
    return JsonResponse({'status': 'active'})
