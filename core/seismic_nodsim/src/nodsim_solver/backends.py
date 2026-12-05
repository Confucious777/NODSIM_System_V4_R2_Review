"""Optional linear algebra backends. CUDA performs the same FP64 Newton solve."""
from scipy.linalg import solve
from scipy.sparse import csc_matrix
from scipy.sparse.linalg import spsolve


class LinearBackend:
    def __init__(self,name):
        self.name = name
        self.torch = None
        if name == 'cuda_dense':
            try:
                import torch
            except ImportError as error:
                raise ValueError('cuda_dense requires a CUDA-enabled PyTorch install') from error
            if not torch.cuda.is_available():
                raise ValueError('CUDA runtime is unavailable')
            self.torch = torch
        elif name not in ('cpu_dense','cpu_sparse'):
            raise ValueError('available backends are cpu_dense, cpu_sparse, cuda_dense and auto')

    def solve(self,matrix,rhs):
        if self.name == 'cpu_dense':
            return solve(matrix,rhs,check_finite=False)
        if self.name == 'cpu_sparse':
            return spsolve(csc_matrix(matrix),rhs)
        torch = self.torch
        a = torch.as_tensor(matrix,device='cuda',dtype=torch.float64)
        b = torch.as_tensor(rhs,device='cuda',dtype=torch.float64)
        return torch.linalg.solve(a,b).cpu().numpy()
